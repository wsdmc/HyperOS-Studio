"""Reviewed video UI eligibility and application-only temperature cutoffs.

Discover semantic roles across all DEX shards, validate an R8-invariant and
resource-ID-invariant semantic contract, then apply one package transaction.
Native capabilities and failure paths remain real.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from diagnostics_core import one
from fresh_evidence import canonical
from patch_profiles import Tree, Plan, PatchError, require, annotations, _manifest_package, _result

VERSION = 1
PROFILE = "security-video-features"
PACKAGE = "com.miui.securitycenter"
STATE = ".security-video-features-state.json"
CONTRACT = "security_video_reviewed_contract.json"
CONTRACT_SCHEMA = 2
STR = "Ljava/lang/String;"
CTX = "Landroid/content/Context;"
VIEW = "Landroid/view/View;"
LIST = "Ljava/util/List;"
TARGET_COUNT = 13
WITNESS_COUNT = 39

BOOT_PREFIXES = (
    "Landroid/", "Ljava/", "Ljavax/", "Ldalvik/", "Lorg/json/", "Lorg/xml/",
    "Lmiui/os/Build;", "Lmiui/util/FeatureParser;",
)
ANDROIDX_MIUIX_PREFIXES = ("Landroidx/", "Lmiuix/")
R8_SHORT_RE = re.compile(r"^[a-zA-Z]{1,2}\d*$")
RES_HEX_RE = re.compile(r"\b0x7f[0-9a-fA-F]{6}\b")
CALL_ORDER_RE = re.compile(r"\binvoke-[^\n]*?,\s*(L[^;\s]+;->[^\s(]+\([^\n]*?\)[^\s,]+)")
REFERENCE_RE = re.compile(r"(L[^;\s]+;)->([^\s(:]+)(\([^\s)]*\)[^\s,]+|:[^\s,]+)|L[^;\s]+;")

HUB_ROLES = frozenset({
    "cinema_layout",
    "detail_list",
    "entry_eligibility",
    "legacy_panel",
    "main_panel",
    "witness:cinema_start",
    "witness:video_function_enum",
})
HUB_REQUIRED_STRINGS = {
    "cinema_layout": ["TheatreModeUtils", "support status="],
    "detail_list": ["VBFunctionManager", "video_advanced_settings", "video_dolby", "video_srs_premium_sound"],
    "entry_eligibility": ["VBFunctionDolbyVision", "isSupport: currentAppPkg = "],
    "legacy_panel": [],
    "main_panel": [],
    "witness:cinema_start": ["Current mode: ", "Display Style=", "TheatreModeUtils", "debug.media.video.ve"],
    "witness:video_function_enum": ["ADVANCED_SETTINGS", "DYNAMIC_FPS", "VIDEO_DIVISION", "VIDEO_DOLBY"],
}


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


def _outside_literals(line, fn):
    pieces = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', line)
    for idx in range(0, len(pieces), 2):
        pieces[idx] = fn(pieces[idx])
    return "".join(pieces)


def _normalize_skeleton(method, owners, role_methods):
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
        if _is_stable_member(cls, name):
            return f"{mapped_cls}->{name}{mapped_suffix}"
        kind = "m" if suffix.startswith("(") else "f"
        key = (kind, cls, name, mapped_suffix)
        if key not in local_members:
            local_members[key] = f"{kind}{len(local_members)}"
        return f"{mapped_cls}->{local_members[key]}{mapped_suffix}"

    lines = canonical(method.text)
    output = []
    for idx, line in enumerate(lines):
        if idx == 0 and line.startswith(".method "):
            require(line.endswith(method.signature), "Video method declaration mismatch")
            prefix = line[:-len(method.signature)]
            output.append(f"{prefix}{role_methods[method.identity]}({map_types(method.params)}){map_types(method.ret)}")
            continue
        output.append(_outside_literals(line, lambda s: REFERENCE_RE.sub(map_token, RES_HEX_RE.sub("0x7f_RES", s))))
    return "\n".join(output)


def _normalize_sig_type(cls, owners):
    if cls in owners:
        return owners[cls]
    if _is_stable_class(cls):
        return cls
    return "Lapp/Ref;"


def _normalize_desc(desc, owners):
    return re.sub(r"L[^;\s]+;", lambda m: _normalize_sig_type(m[0], owners), desc)


def normalized_contract(targets, witnesses):
    """Build R8-invariant and resource-ID-invariant video semantic contract."""
    rows = [(role, targets[role]) for role in sorted(targets)]
    rows += [("witness:" + role, witnesses[role]) for role in sorted(witnesses)]
    require(len({item.identity for _, item in rows}) == len(rows),
            "Duplicate reviewed video method roles")
    owners, role_methods, role_labels = {}, {}, {}
    for index, (role, item) in enumerate(rows):
        owners.setdefault(item.owner, "Lreviewed/video/C" + str(len(owners)) + ";")
        role_methods[item.identity] = "role_method_" + str(index)
        role_labels[item.identity] = role

    skeletons = {}
    hubs = {}
    for role, item in rows:
        if role not in HUB_ROLES:
            skeletons[role] = _normalize_skeleton(item, owners, role_methods)
            continue
        calls = CALL_ORDER_RE.findall(item.body)
        role_call_counts = {}
        fw_calls = set()
        for c in calls:
            if c in role_labels:
                rlabel = role_labels[c]
                role_call_counts[rlabel] = role_call_counts.get(rlabel, 0) + 1
            else:
                cls, rest = c.split("->", 1)
                mname, proto = rest.split("(", 1)
                if _is_stable_class(cls) and _is_stable_member(cls, mname):
                    fw_calls.add(f"{cls}->{mname}({_normalize_desc(proto, owners)}")
        req_strings = HUB_REQUIRED_STRINGS[role]
        require(all(any(req in s for s in item.strings) for req in req_strings),
                f"Missing required video string anchor in {role}")
        hubs[role] = {
            "owner": owners[item.owner],
            "params": _normalize_desc(item.params, owners),
            "ret": _normalize_desc(item.ret, owners),
            "static": item.static,
            "constructor": item.name in ("<init>", "<clinit>"),
            "required_strings": req_strings,
            "role_call_counts": dict(sorted(role_call_counts.items())),
            "has_packed_switch": (".packed-switch " in item.body),
            "framework_calls": sorted(fw_calls),
        }
    return {"skeletons": skeletons, "hubs": hubs}


def _verify_contract(actual, reviewed):
    require(actual.get("skeletons") == reviewed.get("skeletons"),
            "Video reviewed gate/capability/control instruction contract changed")
    act_hubs = actual.get("hubs", {})
    exp_hubs = reviewed.get("hubs", {})
    require(set(act_hubs) == set(exp_hubs), "Video hub role set changed")
    for role, exp in exp_hubs.items():
        act = act_hubs[role]
        for key in ("owner", "params", "ret", "static", "constructor",
                    "required_strings", "role_call_counts", "has_packed_switch"):
            require(act.get(key) == exp.get(key),
                    f"Video hub {role} semantic contract {key} changed")
        require(set(exp["framework_calls"]) <= set(act.get("framework_calls", ())),
                f"Video hub {role} lost required framework calls")


def _callee(tree, source, label, **filters):
    return one([m for m in tree.find(**filters) if m.identity in source.calls], label)


def _callers(tree, source):
    return list(tree.callers_of.get(source.identity, ()))


def locate(tree):
    """No obfuscated class or method name is an input to a locator."""
    t, w = {}, {}
    w["vpp_setter"] = tree.one("video VPP setter", params="Z", ret="V", static=True,
                               strings=("setVppStatus: ", "VideoEffectUtils", "debug.media.video.vpp"))
    effects = w["vpp_setter"].owner
    w["vpp_capability"] = _callee(tree, w["vpp_setter"], "real VPP capability",
                                  owner=effects, params="", ret="Z", static=True)
    w["vpp_package"] = _callee(tree, w["vpp_setter"], "real VPP package capability",
                               owner=effects, params=STR, ret="Z", static=True)
    w["current_package"] = _callee(tree, w["vpp_setter"], "current video package",
                                   params="", ret=STR, static=True)
    require("pref_current_video_app" in w["current_package"].strings,
            "Video current-package SharedPreferences key changed")
    w["ais_capability"] = tree.one("real AIS capability", owner=effects,
        params="", ret="Z", static=True, strings=("debug.config.media.video.ais.support",))
    w["ais_package"] = tree.one("real AIS package capability", owner=effects,
        params=STR, ret="Z", static=True, calls=(w["ais_capability"].identity,))
    w["ais_setter"] = tree.one("video AIS setter", owner=effects, params="Z", ret="V",
        static=True, strings=("debug.media.video.ais",))
    t["vpp_detail_eligibility"] = tree.one("advanced detail model eligibility",
        params="", ret="Z", static=False,
        strings=("isSupport: func=", "AdvancedSettingsModel"),
        calls=(w["vpp_package"].identity, w["vpp_capability"].identity))
    w["frc_package"] = one([m for m in tree.find(owner=effects, params=STR, ret="Z", static=True)
        if m.identity in t["vpp_detail_eligibility"].calls
        and m.identity != w["vpp_package"].identity], "preserved FRC package predicate")
    triple = tuple(w[k].identity for k in ("ais_package", "vpp_package", "frc_package"))
    t["main_panel"] = one([m for m in tree.find(static=True, ret="V", calls=triple)
        if re.fullmatch(re.escape(STR) + r"L[^;]+;", m.params)], "video main panel builder")
    manager = t["main_panel"].owner
    require(re.fullmatch(re.escape(STR) + r"L[^;]+;", t["main_panel"].params),
            "Video panel prototype changed")
    t["legacy_panel"] = tree.one("video alternate panel builder", owner=manager,
        static=True, params="", ret="V",
        calls=(w["ais_capability"].identity, w["vpp_capability"].identity))
    t["detail_list"] = tree.one("video detail list builder", owner=manager,
        static=True, ret=LIST, calls=triple,
        strings=("video_advanced_settings", "VBFunctionManager"))
    t["entry_eligibility"] = tree.one("video entry eligibility", params="", ret="Z",
        static=False, calls=triple, strings=("isSupport: currentAppPkg = ", "VBFunctionDolbyVision"))
    t["ais_detail_eligibility"] = tree.one("AIS detail model eligibility", params="", ret="Z",
        static=False, calls=(w["ais_capability"].identity,))
    t["ais_click"] = tree.one("AIS control click", owner=t["ais_detail_eligibility"].owner,
        name="onClick", params=VIEW, ret="V", static=False, calls=(w["ais_setter"].identity,))
    t["vpp_click"] = tree.one("VPP control click", owner=t["vpp_detail_eligibility"].owner,
        name="onClick", params=VIEW, ret="V", static=False, calls=(w["vpp_setter"].identity,))
    w["advanced_function_names"] = tree.one("advanced model function IDs",
        owner=t["vpp_detail_eligibility"].owner, params="", ret=STR, static=False,
        strings=("image_contour_enhancement_switch", "dynamic_picture_compensation_switch"))
    w["video_function_enum"] = tree.one("video function enum", name="<clinit>",
        strings=("VIDEO_DIVISION", "ADVANCED_SETTINGS", "DYNAMIC_FPS", "VIDEO_DOLBY"))

    t["cinema_eligibility"] = tree.one("cinema eligibility", params=STR, ret="Z", static=True,
        strings=("supportTheatreModeFeature = ", "TheatreModeUtils"))
    cinema = t["cinema_eligibility"].owner
    w["cinema_audio_product_gate"] = _callee(tree, t["cinema_eligibility"],
        "cinema product/audio eligibility", owner=cinema, params="", ret="Z", static=True)
    w["cinema_visual_capability"] = _callee(tree, t["cinema_eligibility"],
        "cinema real visual capability", owner=cinema, params=STR, ret="Z", static=True)
    w["cinema_current_eligibility"] = tree.one("cinema current package eligibility",
        owner=cinema, params="", ret="Z", static=True, calls=(t["cinema_eligibility"].identity,))
    t["cinema_layout"] = tree.one("cinema layout eligibility", params=CTX + "ZZ", ret=VIEW,
        static=False, strings=("support status=", "TheatreModeUtils"),
        calls=(w["cinema_current_eligibility"].identity,))
    w["cinema_start"] = tree.one("cinema real execution", owner=cinema, params="", ret="V",
        static=True, strings=("Current mode: ", "Display Style=", "debug.media.video.ve"))
    t["cinema_click"] = one([m for m in _callers(tree, w["cinema_start"])
        if m.static and m.ret == "V" and re.fullmatch(r"L[^;]+;" + re.escape(VIEW), m.params)],
        "cinema UI enable action")

    w["temperature_reader"] = tree.one("video temperature reader", params="", ret="F",
        static=False, strings=("read board temp fail, node=", "VideoToolboxTempMonitor"))
    monitor = w["temperature_reader"].owner
    t["temperature_cutoff"] = tree.one("video overheat feature cutoff", owner=monitor,
        params="", ret="V", static=False, strings=("Overheat: effects disabled",))
    w["temperature_cinema_consumer"] = tree.one("cinema temperature consumer",
        strings=("updateTheatreButtons", "VBFunctionGroupTheatre"))
    t["temperature_ui_state"] = one(
        [m for m in tree.find(owner=monitor, params="", ret="Z", static=False)
         if m.identity in w["temperature_cinema_consumer"].calls],
        "video overheat UI getter")
    w["temperature_sampler"] = tree.one("video temperature sampling loop", params="", ret="V",
        static=False, strings=("temp=", "VideoToolboxTempMonitor"))
    w["temperature_register"] = tree.one("video temperature registration", owner=monitor,
        params=STR, ret="V", strings=("Already registered.",))
    w["temperature_unregister"] = tree.one("video temperature unregistration", owner=monitor,
        params="", ret="V", strings=("Never registered.",))
    w["temperature_recovery"] = tree.one("video temperature recovery", owner=monitor,
        params="", ret="V", strings=("Recovered: effects can be restored by business if needed",))
    w["temperature_entry_consumer"] = tree.one("video entry temperature consumer",
        owner=t["entry_eligibility"].owner, params="", ret="Z",
        calls=(t["temperature_ui_state"].identity,))
    require({m.identity for m in _callers(tree, t["temperature_ui_state"])} ==
            {w["temperature_entry_consumer"].identity, w["temperature_cinema_consumer"].identity},
            "Video temperature UI getter gained an unreviewed consumer")

    # Real capabilities and their existing exception/empty-array handling are witnesses.
    w["service_device_query"] = tree.one("VideoBoxVpp device capability query", params="", ret="[I",
        strings=("getVppCapability", "getDeviceSupportAllFeatures fail "))
    wrapper = w["service_device_query"].owner
    w["service_package_query"] = tree.one("VideoBoxVpp package capability query", owner=wrapper,
        params=STR, ret="[I", strings=("getWhitelistByClient", "getWhitelistByClient fail : "))
    w["service_initialization"] = tree.one("VideoBoxVpp initialization", owner=wrapper,
        params="", ret="V", strings=("android.media.VideoBoxVpp", "initVideoService fail "))
    for role in ("vpp_capability", "ais_capability", "vpp_package", "ais_package"):
        source = w[role]
        w["service_" + role] = _callee(tree, source, "service " + role, owner=wrapper, ret="Z")
    w["vpp_vendor_property"] = tree.one("legacy vendor VPP support", owner=effects,
        params="", ret="Z", static=True, strings=("ro.vendor.media.video.vpp.support",))
    w["vpp_aie_property"] = tree.one("legacy AIE support", owner=effects,
        params="", ret="Z", static=True, strings=("debug.config.media.video.aie.support",))
    for role in ("vpp_package", "ais_package"):
        w["fallback_" + role] = one([tree.by_id[c] for c in w[role].calls if c in tree.by_id
            and tree.by_id[c].owner == effects and tree.by_id[c].params == STR],
            "legacy " + role + " allowlist")
    visual = w["cinema_visual_capability"]
    w["cinema_visual_feature_parser"] = _callee(tree, visual, "cinema FeatureParser capability",
        params="", ret="Z", strings=("support_videobox_cinema_adapt_ce",))
    w["cinema_service_mode"] = _callee(tree, visual, "cinema modern service mode",
        owner=cinema, params="", ret="Z")
    w["cinema_package_capability"] = _callee(tree, visual, "cinema package capability",
        owner=effects, params=STR, ret="Z")
    w["service_cinema_package"] = _callee(tree, w["cinema_package_capability"],
        "service cinema package capability", owner=wrapper, params=STR, ret="Z")
    w["cinema_visual_setter"] = tree.one("cinema DFM execution and failure handling",
        params="I", ret="V", static=True,
        strings=("setCinemaVisionWith3d: ", "setCinemaVisionWith3d failed DFM=null"))
    w["cinema_stored_package"] = tree.one("cinema stored package state", params=STR, ret="Z",
        static=True, strings=("pref_video_theatre_status",), calls=(t["cinema_eligibility"].identity,))
    w["cinema_stored_current"] = tree.one("cinema stored current state", params="", ret="Z",
        static=True, strings=("pref_video_theatre_status",), calls=(w["cinema_current_eligibility"].identity,))
    require(len(t) == TARGET_COUNT and len({m.identity for m in t.values()}) == TARGET_COUNT,
            "Video target roles overlap")
    require(not ({m.identity for m in t.values()} & {m.identity for m in w.values()}),
            "Video target/witness overlap")
    require(len(w) == WITNESS_COUNT and len({m.identity for m in w.values()}) == WITNESS_COUNT,
            "Video witness roles overlap or are incomplete")
    return t, w


def _force_result(text, identity, value, label):
    pattern = re.compile(r"(^[ \t]*invoke-[^\n]+,\s*" + re.escape(identity)
        + r"[ \t]*\n(?:[ \t]*\n|[ \t]*\.(?:line|local|end local|restart local)[^\n]*\n)*"
        + r"[ \t]*move-result (?P<reg>[vp]\d+)[ \t]*$)", re.M)
    found = list(pattern.finditer(text))
    require(len(found) == 1, label + ": expected one result producer")
    m = found[0]
    return text[:m.end()] + "\n\n    const/4 " + m["reg"] + ", " + hex(value) + text[m.end():]


def _lift_first_branch(text, identity, label):
    pattern = re.compile(r"(^[ \t]*invoke-static [^\n]+,\s*" + re.escape(identity)
        + r"[ \t]*\n\s*move-result (?P<reg>[vp]\d+)\s*\n\s*)"
        + r"if-eqz (?P=reg), :[^\s]+", re.M)
    require(len(pattern.findall(text)) == 1, label + ": one eligibility branch required")
    return pattern.sub(lambda m: m[1] + "nop", text, count=1)


def _guard_control(method, setter, package, capability, label):
    """Guard only the matching control, reuse its existing boolean register."""
    pattern = re.compile(r"(?P<load>^[ \t]*iget-boolean (?P<reg>[vp]\d+), (?P<self>[vp]\d+), "
        + r"(?P<field>L[^;]+;->[^\s]+:Z)[ \t]*\n\s*)"
        + r"invoke-static \{(?P=reg)\}, " + re.escape(setter.identity), re.M)
    match = one(list(pattern.finditer(method.text)), label + " pending boolean source")
    register, receiver, field = match["reg"], match["self"], match["field"]
    apply_label = ":video_apply_" + label
    require(apply_label not in method.text, "Video injected label already exists")
    guard = (f"    iget-boolean {register}, {receiver}, {field}\n\n"
        f"    if-eqz {register}, {apply_label}\n\n"
        f"    invoke-static {{}}, {package.identity}\n\n"
        f"    move-result-object {register}\n\n"
        f"    invoke-static {{{register}}}, {capability.identity}\n\n"
        f"    move-result {register}\n\n"
        f"    if-nez {register}, {apply_label}\n\n"
        f"    const/4 {register}, 0x0\n\n"
        f"    iput-boolean {register}, {receiver}, {field}\n\n"
        f"    return-void\n\n    {apply_label}\n")
    start = match.start()
    if label == "ais":
        loads = list(re.finditer(r"^[ \t]*iget-boolean " + re.escape(register) + ", "
            + re.escape(receiver) + ", " + re.escape(field) + r"[ \t]*$", method.text, re.M))
        require(len(loads) == 2 and loads[1].start() == start, "AIS setting order changed")
        start = loads[0].start()
    return method.text[:start] + guard + method.text[start:]


def _guard_cinema(method, entry, capability):
    pattern = re.compile(r"^[ \t]*invoke-static \{\}, " + re.escape(entry.identity) + r"[ \t]*$", re.M)
    match = one(list(pattern.finditer(method.text)), "cinema start call")
    tail = method.text[match.end():]
    register = one(re.findall(r"^\s*const/4 ([vp]\d+), 0x1\s*$", tail, re.M),
                   "cinema available local register")
    mark = ":video_apply_cinema"
    require(mark not in method.text, "Cinema label already exists")
    guard = (f"    invoke-static {{}}, {capability.identity}\n\n"
        f"    move-result {register}\n\n    if-nez {register}, {mark}\n\n"
        f"    return-void\n\n    {mark}\n")
    return method.text[:match.start()] + guard + method.text[match.start():]


def build(tree):
    targets, witnesses = locate(tree)
    path = Path(__file__).with_name(CONTRACT)
    require(path.is_file() and not path.is_symlink(), "Video reviewed contract missing")
    try:
        reviewed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PatchError("Invalid video reviewed contract: " + str(exc)) from exc
    require(reviewed.get("schema") == CONTRACT_SCHEMA and reviewed.get("package") == PACKAGE,
            "Video reviewed contract identity changed")
    _verify_contract(normalized_contract(targets, witnesses), reviewed.get("contract", {}))
    plan = Plan(tree)
    force = {
        "main_panel": ("ais_package", "vpp_package"),
        "legacy_panel": ("ais_capability", "vpp_capability"),
        "detail_list": ("ais_package", "vpp_package"),
        "entry_eligibility": ("ais_package", "vpp_package"),
        "vpp_detail_eligibility": ("vpp_package",),
        "ais_detail_eligibility": ("ais_capability",),
        "cinema_layout": ("cinema_current_eligibility",),
    }
    for role in sorted(targets):
        m = targets[role]
        if role in force:
            after = m.text
            for source in force[role]:
                after = _force_result(after, witnesses[source].identity, 1, role + "/" + source)
            action = "show-ui-preserve-native-capabilities"
        elif role in ("ais_click", "vpp_click"):
            kind = role.split("_")[0]
            after = _guard_control(m, witnesses[kind + "_setter"], witnesses["current_package"],
                                   witnesses[kind + "_package"], kind)
            action = "require-real-capability-before-enable-preserve-disable"
        elif role == "cinema_eligibility":
            after = _lift_first_branch(m.text, witnesses["cinema_audio_product_gate"].identity, role)
            action = "remove-product-audio-qualification-retain-visual-capability"
        elif role == "cinema_click":
            after = _guard_cinema(m, witnesses["cinema_start"], witnesses["cinema_current_eligibility"])
            action = "require-real-visual-capability-before-cinema-enable"
        elif role == "temperature_ui_state":
            pattern = re.compile(r"^[ \t]*iget-boolean ([vp]\d+), [vp]\d+, L[^;]+;->[^\s]+:Z[ \t]*$", re.M)
            require(len(pattern.findall(m.text)) == 1, "Video thermal UI getter source changed")
            after = pattern.sub(lambda found: "    const/4 " + found[1] + ", 0x0", m.text)
            action = "remove-video-ui-temperature-lock"
        elif role == "temperature_cutoff":
            registers = one(re.findall(r"^[ \t]*\.(?:locals|registers) [^\n]+", m.text, re.M),
                            "video cutoff register declaration")
            after = f".method {m.head}\n{registers}\n\n" + annotations(m.body) + "    return-void\n.end method"
            action = "stop-video-feature-autoclose-preserve-thermal-measurement"
        else:
            raise PatchError("Unplanned video target role " + role)
        plan.add(role, m, after, action)
    require(len(plan.changes) == TARGET_COUNT, "Incomplete video plan")
    plan.witnesses = [{"class": m.owner, "signature": m.signature, "exact": m.text}
                      for _, m in sorted(witnesses.items())]
    plan.notes = [
        "Show AIS, VPP contour enhancement and cinema UI on all models. UI exposure is not "
        "proof of an active enhancement; the original VideoBoxVpp device/package capability "
        "arrays, service exceptions, legacy capability properties and DFM failure handling remain.",
        "AIS and VPP enable clicks require their original package predicates; unsupported "
        "clicks do not persist an enabled preference. Existing disable paths remain reachable. "
        "Cinema drops only the product/audio eligibility branch and keeps real visual support "
        "for saved-state reads and enable actions. UI layout alone is open on unsupported models.",
        "Remove only VideoToolboxTempMonitor's feature autoclose and its two UI heat-lock consumers. "
        "Actual board temperature reading, 41/39 degree comparisons, 600-second cooldown and "
        "monitor lifecycle remain. Hardware/system thermal protection is outside this patch.",
        "FRC/MEMC, dynamic refresh rate, Dolby audio/vision, their menu predicates, implementation "
        "and existing cinema interoperation are unchanged. No PowerKeeper, VideoBoxVpp, "
        "SurfaceFlinger, device XML, ROM, shared automation or phone is modified by this stage.",
        "All source roles are resolved across all DEX directories, then checked against a fixed "
        "reviewed full-method contract. Missing/duplicate roles, unknown instructions/side effects, "
        "register geometry changes or altered witnesses fail before any source write. "
        "Only independently located reviewed method roles may rename. Unreviewed calls and "
        "fields remain fully literal; arbitrary register renumbering is not normalized.",
    ]
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for video feature stage")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "Video state cannot be a symlink")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PatchError("Invalid video state: " + str(exc)) from exc
        require(isinstance(state, dict) and state.get("version") == VERSION
                and state.get("profile") == PROFILE and state.get("package") == PACKAGE,
                "Video state identity mismatch")
        require(set(state) == {"version", "profile", "package", "changes", "witnesses", "notes"},
                "Unexpected video evidence fields")
        require(isinstance(state.get("changes"), list) and len(state["changes"]) == TARGET_COUNT
                and all(isinstance(item, dict) and set(item) ==
                        {"rule", "identity", "file", "action", "before", "after"}
                        and all(isinstance(value, str) for value in item.values())
                        for item in state["changes"]),
                "Video state target count changed")
        require(isinstance(state.get("witnesses"), list) and len(state["witnesses"]) == WITNESS_COUNT
                and all(isinstance(item, dict) and set(item) == {"class", "signature", "exact"}
                        and all(isinstance(value, str) for value in item.values())
                        for item in state["witnesses"]), "Invalid video witness evidence")
        require(isinstance(state.get("notes"), list)
                and all(isinstance(note, str) for note in state["notes"]), "Invalid video evidence notes")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))
    plan = build(tree)
    outputs = {}
    for change in plan.changes:
        method = tree.by_id[change["identity"]]
        require(not method.path.is_symlink(), "Video target cannot be a symlink")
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
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decoded", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(apply(args.decoded), ensure_ascii=False, indent=2))
    except PatchError as exc:
        parser.exit(2, "REVIEW REQUIRED: " + str(exc) + "\n")
