"""Reviewed battery display, explicit-confirmation wait, homepage text and sidebar.

No rule learns a contract from an unrecognized APK. Semantic locators and
normalized contracts operate on R8-invariant and resource-ID-invariant smali
signatures, failing closed if privacy, consent or display semantics change.
"""
from __future__ import annotations

import json
import re
import struct
import sys
import zipfile
from pathlib import Path

from patch_profiles import (Tree, Plan, Method, PatchError, require, CLASS_RE,
                            METHOD_RE, _manifest_package, _result)
from fresh_evidence import canonical

VERSION = 2
PROFILE = "security-battery-ui"
PACKAGE = "com.miui.securitycenter"
STATE = ".privacy-security-battery-ui-state.json"
CONTRACT = "security_battery_ui_reviewed_contract.json"
CONTRACT_SCHEMA = 3
HELPER = "Lorg/oneplus13/port/securityui/BatteryPageDisplay;"
SCORE_HELPER = "Lorg/oneplus13/port/securityui/HomeScoreDisplay;"
STR = "Ljava/lang/String;"
SEQ = "Ljava/lang/CharSequence;"
OBJ = "Ljava/lang/Object;"
LIST = "Ljava/util/List;"
VIEW = "Landroid/view/View;"
TEXT = "Landroid/widget/TextView;"
FRAGMENT = "Landroidx/fragment/app/Fragment;"
PREF = "Landroidx/preference/Preference;"
PREF_FRAGMENT = "Landroidx/preference/PreferenceFragmentCompat;"
CANONICAL_RV_ADAPTER = "Landroidx/recyclerview/widget/RecyclerView$Adapter;"

BOOT_PREFIXES = (
    "Landroid/", "Ljava/", "Ljavax/", "Ldalvik/", "Lorg/json/", "Lorg/xml/",
)
ANDROIDX_MIUIX_PREFIXES = ("Landroidx/", "Lmiuix/")
R8_SHORT_RE = re.compile(r"^[a-zA-Z]{1,2}\d*$")
RES_HEX_RE = re.compile(r"\b0x7f[0-9a-fA-F]{6}\b")
MEMBER = re.compile(r"(L[^;\s]+;)->([^\s(:]+)(\([^\s)]*\)[^\s,]+|:[^\s,]+)")
REFERENCE = re.compile(MEMBER.pattern + r"|L[^;\s]+;")
TYPE_TOKENS_RE = re.compile(r"\[*L[^;\s]+;|\[*[ZBCSIFJD]")

RETAINED_BATTERY_KEYS = (
    "reference_current_temp",
    "reference_toady_charge_time",
    "reference_cycle_count",
    "reference_production_date",
    "reference_first_use_date",
)
PROTECT_BATTERY_KEYS = (
    "preference_key_category_battery_protect",
    "category_features_battery_protect",
    "cb_charge_normal",
    "cb_always_charge_protect",
    "cb_intellect_charge_protect",
    "key_once_no_protect",
)
SIDEBAR_TEN_ROLES = (
    "sidebar_slots",
    "sidebar_view",
    "sidebar_adapter_create",
    "sidebar_add",
    "sidebar_remove",
    "sidebar_loaded",
)
SIDEBAR_SIXTEEN_ROLES = (
    "sidebar_map_0",
    "sidebar_map_1",
    "sidebar_map_2",
    "sidebar_pin_update",
)
SKELETON_ROLES = frozenset({
    "permission_length",
    "permission_render",
    "permission_bind",
    "permission_click",
    "permission_result",
    "permission_tick",
    "permission_timer_ctor",
    "score_render",
    "home_frame_0",
    "home_frame_1",
    "home_frame_2",
    "home_frame_3",
    "home_frame_4",
    "sidebar_slots",
    "sidebar_selected_count",
    "sidebar_enable",
    "sidebar_add",
    "sidebar_remove",
    "sidebar_loaded",
    "sidebar_adapter_create",
    "sidebar_map_0",
    "sidebar_map_1",
    "sidebar_map_2",
    "battery_destroy",
    "battery_text_ctor",
    "battery_text_setter",
})
REQUIRED_STRINGS = {
    "battery_page": sorted({
        "preference_key_category_battery_info",
        "reference_battery_health",
        *RETAINED_BATTERY_KEYS,
        *PROTECT_BATTERY_KEYS,
    }),
    "permission_anchor": ["InterceptPermissionFragment", "KEY_ALLOW_ENABLE"],
    "permission_create": ["KET_STEP_COUNT"],
    "permission_data": ["permName"],
    "score_animation": ["FlipScore"],
    "sidebar_anchor": ["DockEditPage", "quickModels: ", "tempList: "],
    "sidebar_load": [",,", "generate quickInfo error ", "load app from freefrom error!!!"],
    "sidebar_pin_enum": ["PINNABLE", "PINNED", "UNPINNABLE"],
}


def one(values, label):
    values = list(values)
    require(len(values) == 1, f"{label}: expected one, found {len(values)}")
    return values[0]


def calls_in_order(method):
    return re.findall(r"\binvoke-[^\n]*?,\s*(L[^;\s]+;->[^\s(]+\([^\n]*?\)[^\s,]+)", method.body)


def linked(tree, method, **criteria):
    return [tree.by_id[c] for c in calls_in_order(method) if c in tree.by_id
            and all(getattr(tree.by_id[c], key) == value for key, value in criteria.items())]


def _inherits(tree, cls, target_super):
    seen = set()
    cur = cls
    while cur and cur not in seen:
        if cur == target_super:
            return True
        seen.add(cur)
        if cur not in tree.classes:
            return False
        cur = tree.classes[cur][1]
    return False


def _discover_rv_adapter(tree):
    set_adapters = [
        m for m in tree.find(owner="Landroidx/recyclerview/widget/RecyclerView;",
                             name="setAdapter", ret="V", static=False)
        if re.fullmatch(r"Landroidx/recyclerview/widget/RecyclerView\$[^;]+;", m.params)
    ]
    set_adapter = one(set_adapters, "RecyclerView.setAdapter")
    rv_adapter = set_adapter.params
    notify_changed = tree.one(
        "RecyclerView.Adapter.notifyDataSetChanged",
        owner=rv_adapter, name="notifyDataSetChanged", params="", ret="V", static=False,
    )
    return set_adapter, rv_adapter, notify_changed


def _frame_setup_body(tree, getter, init):
    if "Landroid/view/View;->findViewById(I)Landroid/view/View;" in init.calls:
        return True, init.body
    callees = linked(tree, init, owner=getter.owner, params="", ret="V")
    callee = one(callees, "homepage delegated inflation setup " + getter.owner)
    require("Landroid/view/View;->findViewById(I)Landroid/view/View;" in callee.calls,
            "Homepage delegated setup missing findViewById: " + getter.owner)
    return False, callee.body


def _frame_semantic_key(tree, getter, init):
    inline_find, setup_body = _frame_setup_body(tree, getter, init)
    return (
        inline_find,
        "Landroid/view/ViewStub;" in setup_body,
        "Landroid/widget/Button;" not in setup_body,
    )


def locate(tree):
    found = {}
    # The intercepted permission page is identified by its own bundle/UI strings.
    found["permission_anchor"] = tree.one(
        "permission-page-anchor", name="<init>",
        strings=("KEY_ALLOW_ENABLE", "InterceptPermissionFragment"))
    permission = found["permission_anchor"].owner
    base = found["permission_anchor"].super
    found["permission_render"] = tree.one(
        "permission-countdown-render", owner=permission,
        params="I", ret="V", calls=("Landroid/widget/CompoundButton;->isChecked()Z",
                                    "Landroid/view/View;->setEnabled(Z)V"))
    found["permission_create"] = tree.one(
        "permission-base-create", owner=base,
        name="onCreate", params="Landroid/os/Bundle;", ret="V", strings=("KET_STEP_COUNT",))
    base_length = one({m.identity: m for m in linked(
        tree, found["permission_create"], owner=base, params="", ret="I")}.values(),
        "permission countdown virtual length")
    length_ids = {m.identity for m in linked(tree, found["permission_create"], owner=base, params="", ret="I")}
    require(len(length_ids) == 1, "Permission countdown virtual length changed")
    found["permission_length"] = tree.one(
        "permission-countdown-length", owner=permission,
        name=base_length.name, params="", ret="I")
    found["permission_bind"] = tree.one(
        "permission-bind-buttons", owner=base, params="", ret="V",
        calls=("Landroid/view/View;->setOnClickListener(Landroid/view/View$OnClickListener;)V",))
    found["permission_result"] = tree.one(
        "permission-real-result", owner=base, params="Z", ret="V",
        calls=("Landroid/app/Activity;->setResult(I)V",))
    found["permission_view"] = tree.one(
        "permission-view-init", owner=permission, params=VIEW, ret="V",
        calls=("Landroid/widget/CompoundButton;->setChecked(Z)V",))
    found["permission_data"] = tree.one(
        "permission-countdown-initial-value", owner=permission,
        params="", ret="V", strings=("permName",),
        calls=("Landroid/view/View;->setEnabled(Z)V",))
    handler_ctor = one({m.identity: m for m in linked(
        tree, found["permission_create"], name="<init>", params=base + "I")}.values(),
        "permission countdown handler")
    found["permission_timer_ctor"] = handler_ctor
    found["permission_tick"] = tree.one(
        "permission timer tick", owner=handler_ctor.owner,
        name="handleMessage", params="Landroid/os/Message;", ret="V")
    # Preserve the concrete click listener, including both accept and cancel branches.
    base_ctor = tree.one("permission-base-constructor", owner=base, name="<init>", params="", ret="V")
    click_ctors = [
        m for m in linked(tree, base_ctor, name="<init>", params=base)
        if tree.find(owner=m.owner, name="onClick", params=VIEW, ret="V",
                     calls=(found["permission_result"].identity,))
    ]
    click_ctor = one(click_ctors, "permission click constructor")
    found["permission_click"] = tree.one(
        "permission-real-click", owner=click_ctor.owner,
        name="onClick", params=VIEW, ret="V",
        calls=(found["permission_result"].identity,))

    # Sidebar editor: infer RecyclerView$Adapter dynamically from RecyclerView.setAdapter.
    set_adapter, rv_adapter, notify_changed = _discover_rv_adapter(tree)
    found["sidebar_anchor"] = tree.one(
        "sidebar-editor-anchor", params=LIST, ret="V",
        strings=("quickModels: ", "DockEditPage", "tempList: "))
    editor = found["sidebar_anchor"].owner
    found["sidebar_load"] = tree.one(
        "sidebar-preserved-user-loader", name="run", params="", ret="V",
        strings=("load app from freefrom error!!!", "generate quickInfo error ", ",,"))
    found["sidebar_view"] = tree.one(
        "sidebar-caption-and-view", owner=editor, params="", ret="V",
        calls=("Landroid/content/res/Resources;->getQuantityString(II[Ljava/lang/Object;)" + STR,))
    found["sidebar_adapter_create"] = tree.one(
        "sidebar-app-adapter-create", owner=editor,
        params="Landroidx/recyclerview/widget/RecyclerView;" + LIST,
        calls=(set_adapter.identity,))
    adapter = found["sidebar_adapter_create"].ret
    require(_inherits(tree, adapter, rv_adapter), "Sidebar app adapter no longer extends RecyclerView.Adapter")
    found["sidebar_add"] = one(
        (m for m in tree.find(owner=editor, ret="V", strings=("icon",))
         if m.params.startswith(adapter + "I")),
        "sidebar addition gate")
    found["sidebar_remove"] = one(
        (m for m in tree.find(owner=editor, ret="V", strings=("icon",))
         if m.params.startswith("I")),
        "sidebar removal gate")
    selected = one(
        {c.split("->")[0] for c in found["sidebar_add"].calls
         if c in tree.by_id and tree.by_id[c].params == "" and tree.by_id[c].ret == "I"
         and c.split("->")[0] != adapter},
        "sidebar selected adapter")
    require(_inherits(tree, selected, rv_adapter), "Sidebar selected adapter no longer extends RecyclerView.Adapter")
    found["sidebar_slots"] = tree.one("sidebar item slots", owner=selected, name="getItemCount", params="", ret="I")
    selected_count = one(
        (m for m in linked(tree, found["sidebar_add"], owner=selected, params="", ret="I")),
        "sidebar selected count")
    enable = one(
        linked(tree, found["sidebar_adapter_create"], owner=adapter, params="Z", ret="V"),
        "sidebar enable adding")
    found["sidebar_selected_count"] = selected_count
    found["sidebar_enable"] = enable
    found["sidebar_loaded"] = tree.one(
        "sidebar-after-load-limit", owner=editor, params="", ret="V",
        calls=(selected_count.identity, enable.identity, notify_changed.identity))
    found["sidebar_pin_enum"] = tree.one(
        "sidebar pin-state enum", name="<clinit>",
        strings=("PINNABLE", "PINNED", "UNPINNABLE"), superclass="Ljava/lang/Enum;")
    pin_enum = found["sidebar_pin_enum"].owner
    const_16_re = re.compile(r"^\s*const/16 [vp]\d+, 0x10\s*$", re.M)
    mappers = [
        m for m in tree.find(params=LIST, ret=LIST, static=False,
                             calls=("Ljava/util/List;->size()I",))
        if pin_enum in m.body and const_16_re.search(m.body)
    ]
    require(len(mappers) == 3 and len({m.owner for m in mappers}) == 1,
            "Sidebar three list pin gates missing or ambiguous")
    mapper_key = lambda m: ("Landroid/content/pm/PackageInfo;" in m.body, "instance-of " in m.body)
    require({mapper_key(m) for m in mappers} == {(False, False), (True, False), (True, True)},
            "Sidebar mapper semantic roles ambiguous")
    mappers.sort(key=mapper_key)
    for index, method in enumerate(mappers):
        found[f"sidebar_map_{index}"] = method
    model = mappers[0].owner
    pin_updates = [
        m for m in tree.find(name="invokeSuspend", params=OBJ, ret=OBJ,
                             contains=(pin_enum, model),
                             calls=("Ljava/util/List;->size()I",))
        if const_16_re.search(m.body)
    ]
    found["sidebar_pin_update"] = one(pin_updates, "sidebar pin transition")

    # A score animation has a stable Android property string even with renamed owners.
    found["score_animation"] = tree.one(
        "score animation anchor", params="II", ret="V",
        strings=("FlipScore",),
        calls=("Landroid/animation/ObjectAnimator;->ofInt(" + OBJ + STR + "[I)Landroid/animation/ObjectAnimator;",))
    score = found["score_animation"].owner
    found["score_render"] = tree.one(
        "score text-only sink", owner=score, params=SEQ, ret="V", static=False,
        calls=(TEXT + "->setText(" + SEQ + ")V",))
    frame_getters = tree.find(name="getScoreText", params="", ret="I", superclass="Landroid/widget/RelativeLayout;")
    require(len(frame_getters) == 5, "Homepage content frame set missing or ambiguous")
    frame_pairs = []
    for getter in frame_getters:
        init = tree.one(
            "homepage inflation witness", owner=getter.owner,
            name="onFinishInflate", params="", ret="V",
            calls=("Landroid/view/View;->onFinishInflate()V",))
        frame_pairs.append((_frame_semantic_key(tree, getter, init), getter, init))
    require(len({key for key, _, _ in frame_pairs}) == 5, "Homepage frame semantic roles ambiguous")
    frame_pairs.sort(key=lambda item: item[0])
    for index, (_, getter, init) in enumerate(frame_pairs):
        found[f"home_frame_{index}"] = getter
        found[f"home_init_{index}"] = init

    found["battery_page"] = tree.one(
        "battery preferences page", name="onCreatePreferences",
        params="Landroid/os/Bundle;" + STR, ret="V",
        strings=("preference_key_category_battery_info",
                 "reference_battery_health", "reference_cycle_count", "reference_current_temp"))
    page = found["battery_page"].owner
    found["battery_destroy"] = tree.one(
        "battery lifecycle cleanup", owner=page, name="onDestroy", params="", ret="V",
        calls=("Landroid/content/ContentResolver;->unregisterContentObserver(Landroid/database/ContentObserver;)V",))
    require(not tree.find(owner=page, name="onResume", params="", ret="V")
            and not tree.find(owner=page, name="onPause", params="", ret="V"),
            "Unreviewed battery page lifecycle override")
    text_type = one(
        re.findall(r'const-string(?:/jumbo)? [vp]\d+, "reference_battery_health".*?'
                   r"check-cast [vp]\d+, (L[^;]+;)", found["battery_page"].body, re.S),
        "battery text preference type")
    found["battery_text_ctor"] = tree.one(
        "battery text constructor", owner=text_type, name="<init>",
        params="Landroid/content/Context;", ret="V")
    found["battery_text_setter"] = tree.one(
        "battery text API", owner=text_type, name="setText", params=STR, ret="V")
    return found


def public_api(tree, found):
    """Resolve inherited public APIs used by the display adapter in this APK."""
    text_type = found["battery_text_ctor"].owner
    category_type = one(
        re.findall(r'const-string(?:/jumbo)? [vp]\d+, "preference_key_category_battery_info".*?'
                   r"check-cast [vp]\d+, (L[^;]+;)", found["battery_page"].body, re.S),
        "battery category type")
    specs = {
        "context": (found["battery_page"].owner, "getContext", "", "Landroid/content/Context;"),
        "find": (found["battery_page"].owner, "findPreference", SEQ, PREF),
        "add": (category_type, "addPreference", PREF, "Z"),
        "intent": (text_type, "setIntent", "Landroid/content/Intent;", "V"),
        "selectable": (text_type, "setSelectable", "Z", "V"),
        "clickable": (text_type, "setClickable", "Z", "V"),
        "touch": (text_type, "setTouchAnimationEnable", "Z", "V"),
        "key": (text_type, "setKey", STR, "V"),
        "order": (text_type, "setOrder", "I", "V"),
        "title": (text_type, "setTitle", SEQ, "V"),
        "visible": (text_type, "setVisible", "Z", "V"),
    }
    methods = {}
    for role, (owner, name, params, ret) in specs.items():
        seen = set()
        while owner in tree.classes and owner not in seen:
            seen.add(owner)
            candidates = tree.find(owner=owner, name=name, params=params, ret=ret)
            if candidates:
                method = one(candidates, "battery public API " + role)
                require("public" in method.head.split() and not method.static,
                        "Battery display API no longer public: " + role)
                methods[role] = method
                break
            owner = tree.classes[owner][1]
        require(role in methods, "Battery public API missing: " + role)
    return methods


def _is_stable_class(cls, rv_adapter):
    if cls == rv_adapter:
        return True
    if cls.startswith(BOOT_PREFIXES):
        return True
    if not cls.startswith(ANDROIDX_MIUIX_PREFIXES):
        return False
    simple = cls[1:-1].split("/")[-1]
    return all(not R8_SHORT_RE.fullmatch(part) for part in simple.split("$"))


def _is_stable_member(cls, name, rv_adapter):
    if name in ("<init>", "<clinit>"):
        return True
    if cls.startswith(BOOT_PREFIXES):
        return True
    if not _is_stable_class(cls, rv_adapter):
        return False
    return not R8_SHORT_RE.fullmatch(name)


def _outside_strings(text, function):
    pieces = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', text)
    for i in range(0, len(pieces), 2):
        pieces[i] = function(pieces[i])
    return "".join(pieces)


def _normalize_skeleton(method, owners, role_methods, rv_adapter):
    local_classes = {}
    local_members = {}

    def map_class(cls):
        if cls == rv_adapter:
            return CANONICAL_RV_ADAPTER
        if cls in owners:
            return owners[cls]
        if _is_stable_class(cls, rv_adapter):
            return cls
        if cls not in local_classes:
            local_classes[cls] = f"Lapp/C{len(local_classes)};"
        return local_classes[cls]

    def map_types(desc):
        return re.sub(r"L[^;\s]+;", lambda m: map_class(m[0]), desc)

    def map_ref(match):
        full = match[0]
        if match[1] is None:
            return map_class(full)
        cls, name, suffix = match[1], match[2], match[3]
        mapped_cls = map_class(cls)
        mapped_suffix = map_types(suffix)
        if full in role_methods:
            return f"{mapped_cls}->{role_methods[full]}{mapped_suffix}"
        if _is_stable_member(cls, name, rv_adapter):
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
            mods = " ".join(method.head.split()[:-1])
            output.append(f".method {mods} role({map_types(method.params)}){map_types(method.ret)}")
            continue
        output.append(_outside_strings(line, lambda s: REFERENCE.sub(map_ref, RES_HEX_RE.sub("0x7f_RES", s))))
    return output


def _normalize_sig_type(cls, owners, rv_adapter):
    if cls == rv_adapter:
        return CANONICAL_RV_ADAPTER
    if cls in owners:
        return owners[cls]
    if _is_stable_class(cls, rv_adapter):
        return cls
    return "Lapp/Ref;"


def _normalize_descriptor(desc, owners, rv_adapter):
    return re.sub(r"L[^;\s]+;", lambda m: _normalize_sig_type(m[0], owners, rv_adapter), desc)


def _framework_calls(method, owners, rv_adapter):
    seen = []
    for call in calls_in_order(method):
        cls, rest = call.split("->", 1)
        name, proto = rest.split("(", 1)
        if _is_stable_class(cls, rv_adapter) and _is_stable_member(cls, name, rv_adapter):
            norm = (_normalize_sig_type(cls, owners, rv_adapter)
                    + "->" + name + "(" + _normalize_descriptor(proto, owners, rv_adapter))
            if norm not in seen:
                seen.append(norm)
    return seen


def _parse_arsc_names(data):
    if len(data) < 12:
        return None
    kind, header, total = struct.unpack_from("<HHI", data, 0)
    if kind != 2 or total != len(data):
        return None

    def read_pool(pos):
        pk, ph, ps = struct.unpack_from("<HHI", data, pos)
        require(pk == 1 and ph >= 28 and pos + ps <= total, "Invalid resources.arsc string pool")
        count, _, flags, start, _ = struct.unpack_from("<5I", data, pos + 8)
        utf8 = bool(flags & 0x100)
        res = []
        for i in range(count):
            at = pos + start + struct.unpack_from("<I", data, pos + ph + 4 * i)[0]
            if utf8:
                v = data[at]
                at += 2 if (v & 0x80) else 1
                n = data[at]
                at += 1
                if n & 0x80:
                    n = ((n & 0x7F) << 8) | data[at]
                    at += 1
                res.append(data[at:at + n].decode("utf-8", errors="replace"))
            else:
                n = struct.unpack_from("<H", data, at)[0]
                at += 2
                if n & 0x8000:
                    n = ((n & 0x7FFF) << 16) | struct.unpack_from("<H", data, at)[0]
                    at += 2
                res.append(data[at:at + n * 2].decode("utf-16le", errors="replace"))
        return res

    id_map = {}
    pos = header
    while pos < total:
        ck, ch, cs = struct.unpack_from("<HHI", data, pos)
        require(8 <= ch <= cs and pos + cs <= total, "Malformed resources.arsc chunk")
        if ck == 0x0200 and ch >= 284:
            pkg_id = struct.unpack_from("<I", data, pos + 8)[0]
            type_off, _, key_off, _ = struct.unpack_from("<4I", data, pos + 268)
            type_id_off = struct.unpack_from("<I", data, pos + 284)[0] if ch >= 288 else 0
            types = read_pool(pos + type_off)
            keys = read_pool(pos + key_off)
            sub, end = pos + ch, pos + cs
            while sub < end:
                tk, th, ts = struct.unpack_from("<HHI", data, sub)
                require(8 <= th <= ts and sub + ts <= end, "Malformed resources.arsc type chunk")
                if tk == 0x0201:
                    tid, tflags = struct.unpack_from("<BB", data, sub + 8)
                    ecount, eoff = struct.unpack_from("<II", data, sub + 12)
                    tname = types[tid - 1] if 1 <= tid <= len(types) else f"type{tid}"
                    full_tid = tid + type_id_off
                    sparse = bool(tflags & 0x01)
                    off16 = bool(tflags & 0x02)
                    if sparse:
                        for i in range(ecount):
                            idx, raw_off = struct.unpack_from("<HH", data, sub + th + 4 * i)
                            eat = sub + eoff + raw_off * 4
                            es, ef = struct.unpack_from("<HH", data, eat)
                            kidx = es if (ef & 0x02) else struct.unpack_from("<I", data, eat + 4)[0]
                            rid = (pkg_id << 24) | (full_tid << 16) | idx
                            if 0 <= kidx < len(keys):
                                id_map.setdefault(rid, f"{tname}/{keys[kidx]}")
                    else:
                        for idx in range(ecount):
                            if off16:
                                ro = struct.unpack_from("<H", data, sub + th + 2 * idx)[0]
                                if ro == 0xFFFF:
                                    continue
                                eat = sub + eoff + ro * 4
                            else:
                                ro = struct.unpack_from("<I", data, sub + th + 4 * idx)[0]
                                if ro == 0xFFFFFFFF:
                                    continue
                                eat = sub + eoff + ro
                            rid = (pkg_id << 24) | (full_tid << 16) | idx
                            if rid in id_map:
                                continue
                            es, ef = struct.unpack_from("<HH", data, eat)
                            kidx = es if (ef & 0x02) else struct.unpack_from("<I", data, eat + 4)[0]
                            if 0 <= kidx < len(keys):
                                id_map[rid] = f"{tname}/{keys[kidx]}"
                sub += ts
        pos += cs
    return id_map


def _optional_arsc_map(tree):
    """Load resources.arsc when adjacent; verify_classes actual_tree has smali only."""
    arsc_file = tree.root / "resources.arsc"
    if arsc_file.is_file() and not arsc_file.is_symlink():
        return _parse_arsc_names(arsc_file.read_bytes())
    archive = tree.root.parent / "original.archive"
    if archive.is_file() and not archive.is_symlink() and zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            if "resources.arsc" in zf.namelist():
                return _parse_arsc_names(zf.read("resources.arsc"))
    return None


def _extract_relational_invariants(tree, found):
    # 1. Battery page preference-key -> field -> removePreference topology
    bpage = found["battery_page"]
    prefs_xml_hex = one(
        re.findall(r"const(?:/high16)? [vp]\d+, (0x7f[0-9a-fA-F]{6})\s+"
                   r"invoke-virtual \{[^}]+\}, Landroidx/preference/PreferenceFragmentCompat;"
                   r"->setPreferencesFromResource\(ILjava/lang/String;\)V", bpage.body),
        "battery preferences XML resource ID")
    cat_field = one(
        re.findall(r'const-string(?:/jumbo)? [vp]\d+, "preference_key_category_battery_info".*?'
                   r"iput-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:L[^;]+;)", bpage.body, re.S),
        "battery category field")
    health_field = one(
        re.findall(r'const-string(?:/jumbo)? [vp]\d+, "reference_battery_health".*?'
                   r"iput-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:L[^;]+;)", bpage.body, re.S),
        "battery health field")
    retained_fields = {}
    for key in RETAINED_BATTERY_KEYS:
        field = one(
            re.findall(r'const-string(?:/jumbo)? [vp]\d+, "' + re.escape(key) + r'".*?'
                       r"iput-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:L[^;]+;)", bpage.body, re.S),
            key + " field binding")
        retained_fields[key] = field
    require(len(set(retained_fields.values())) == len(RETAINED_BATTERY_KEYS)
            and health_field not in retained_fields.values(),
            "Battery preference fields overlap")
    for key, field in retained_fields.items():
        removals = re.findall(
            r"iget-object (?P<cat>[vp]\d+), [vp]\d+, " + re.escape(cat_field) + r"\s+"
            r"iget-object (?P<pref>[vp]\d+), [vp]\d+, " + re.escape(field) + r"\s+"
            r"invoke-virtual \{(?P=cat), (?P=pref)\}, Landroidx/preference/PreferenceGroup;"
            r"->removePreference\(Landroidx/preference/Preference;\)Z",
            bpage.body)
        require(len(removals) == 1, f"Expected single category removal for {key}")
        any_removals = re.findall(
            r"iget-object (?P<pref>[vp]\d+), [vp]\d+, " + re.escape(field) + r"\s+"
            r"invoke-virtual \{[vp]\d+, (?P=pref)\}, L[^;]+;->removePreference\(Landroidx/preference/Preference;\)Z",
            bpage.body)
        require(len(any_removals) == 1, f"Unexpected extra removal for {key}")

    # 2. Permission accept/deny relational button proof across click, view & bind
    pclick = found["permission_click"]
    pview = found["permission_view"]
    pbind = found["permission_bind"]
    res_call = re.escape(found["permission_result"].identity)
    click_branches = re.findall(
        r"invoke-virtual \{[vp]\d+\}, Landroid/view/View;->getId\(\)I\s+"
        r"move-result [vp]\d+\s+const [vp]\d+, (0x7f[0-9a-fA-F]{6})\s+"
        r"if-ne [vp]\d+, [vp]\d+, :[^\s]+\s+"
        r"iget-object (?P<self>[vp]\d+), [vp]\d+, L[^;]+;->[^:\s]+:L[^;]+;\s+"
        r"const/4 (?P<val>[vp]\d+), (0x[01])\s+"
        r"invoke-virtual \{(?P=self), (?P=val)\}, " + res_call,
        pclick.body)
    require(len(click_branches) == 2, "Permission click accept/deny branches changed")
    branch_by_val = {val: rid for rid, _, _, val in click_branches}
    require(set(branch_by_val) == {"0x1", "0x0"} and branch_by_val["0x1"] != branch_by_val["0x0"],
            "Permission click boolean outcomes ambiguous")
    allow_id, deny_id = branch_by_val["0x1"], branch_by_val["0x0"]
    bound_buttons = set(re.findall(
        r"iget-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:Landroid/widget/Button;)",
        pbind.body))
    require(len(bound_buttons) == 2, "Permission button listener binding set changed")
    view_button_map = {}
    for rid, bfield in re.findall(
        r"const [vp]\d+, (0x7f[0-9a-fA-F]{6})\s+"
        r"invoke-virtual \{[vp]\d+, [vp]\d+\}, Landroid/view/View;->findViewById\(I\)Landroid/view/View;\s+"
        r"move-result-object [vp]\d+\s+check-cast [vp]\d+, Landroid/widget/Button;\s+"
        r"iput-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:Landroid/widget/Button;)",
        pview.body):
        view_button_map[rid] = bfield
    require(allow_id in view_button_map and deny_id in view_button_map,
            "Permission click IDs no longer match inflated Button views")
    require({view_button_map[allow_id], view_button_map[deny_id]} == bound_buttons,
            "Permission bound Button fields differ from click/inflated buttons")
    allow_field = view_button_map[allow_id]
    require(allow_field in found["permission_render"].body and allow_field in found["permission_data"].body,
            "Permission countdown render/data no longer controls the allow button")

    # 3. Homepage 5 content frames share one ScoreTextView resource ID & field type
    score_owner = found["score_animation"].owner
    score_ids = set()
    for idx in range(5):
        getter = found[f"home_frame_{idx}"]
        init = found[f"home_init_{idx}"]
        score_field = one(
            re.findall(r"iget-object [vp]\d+, [vp]\d+, (" + re.escape(getter.owner)
                       + r"->[^:\s]+:" + re.escape(score_owner) + r")", getter.body),
            f"home_frame_{idx} score field")
        _, setup_body = _frame_setup_body(tree, getter, init)
        sid = one(
            re.findall(r"const [vp]\d+, (0x7f[0-9a-fA-F]{6})\s+"
                       r"invoke-virtual \{[vp]\d+, [vp]\d+\}, Landroid/view/View;->findViewById\(I\)Landroid/view/View;\s+"
                       r"move-result-object [vp]\d+\s+check-cast [vp]\d+, " + re.escape(score_owner) + r"\s+"
                       r"iput-object [vp]\d+, [vp]\d+, " + re.escape(score_field), setup_body),
            f"home_init_{idx} score view inflation")
        score_ids.add(sid)
    require(len(score_ids) == 1, "Homepage frames no longer inflate a single ScoreTextView ID")
    score_id = next(iter(score_ids))

    # 4. Sidebar plurals & constant counts
    sview = found["sidebar_view"]
    plurals_id = one(
        re.findall(r"const [vp]\d+, (0x7f[0-9a-fA-F]{6})\s+"
                   r"invoke-virtual \{[^}]+\}, Landroid/content/res/Resources;"
                   r"->getQuantityString\(II\[Ljava/lang/Object;\)Ljava/lang/String;", sview.body),
        "sidebar plurals resource ID")
    for role in SIDEBAR_TEN_ROLES:
        matches = re.findall(r"(?m)^\s*const/16 [vp]\d+, 0xa\s*$", found[role].text)
        require(len(matches) == 1, f"Sidebar 10-limit constant count changed in {role}")
    for role in SIDEBAR_SIXTEEN_ROLES:
        matches = re.findall(r"(?m)^\s*const/16 [vp]\d+, 0x10\s*$", found[role].text)
        require(len(matches) == 1, f"Sidebar 16-limit constant count changed in {role}")

    # Optional cross-check against binary resources.arsc when present on disk
    arsc_map = _optional_arsc_map(tree)
    if arsc_map is not None:
        expected_arsc = {
            int(prefs_xml_hex, 16): "xml/charge_protect_preference",
            int(allow_id, 16): "id/intercept_warn_allow",
            int(deny_id, 16): "id/intercept_warn_deny",
            int(score_id, 16): "id/score",
            int(plurals_id, 16): "plurals/gd_app_edit_desc_new",
        }
        for rid, expected_name in expected_arsc.items():
            require(arsc_map.get(rid) == expected_name,
                    f"Binary resources.arsc mismatch for {hex(rid)}: expected {expected_name}, got {arsc_map.get(rid)}")

    return {
        "battery_retained_keys": list(RETAINED_BATTERY_KEYS),
        "battery_protect_keys": list(PROTECT_BATTERY_KEYS),
        "permission_two_button_consent_verified": True,
        "homepage_frame_count": 5,
        "homepage_shared_score_view_verified": True,
        "sidebar_ten_roles": list(SIDEBAR_TEN_ROLES),
        "sidebar_sixteen_roles": list(SIDEBAR_SIXTEEN_ROLES),
    }


def semantic_contract(tree, found, apis):
    """Build normalized R8-invariant and resource-ID-invariant semantic contract."""
    _, rv_adapter, _ = _discover_rv_adapter(tree)
    owners = {}
    for role, method in sorted(found.items()):
        if method.owner not in owners:
            owners[method.owner] = f"Lreview/{role};"
        if role == "permission_anchor" and method.super not in owners:
            owners[method.super] = "Lreview/permission_base;"
    role_methods = {m.identity: role for role, m in found.items()}

    roles_spec = {}
    skeletons = {}
    for role, method in sorted(found.items()):
        linked_roles = sorted({role_methods[c] for c in calls_in_order(method) if c in role_methods})
        req_strings = REQUIRED_STRINGS.get(role, [])
        require(all(any(req in s for s in method.strings) for req in req_strings),
                f"Missing required string anchor in {role}")
        fw_calls = _framework_calls(method, owners, rv_adapter)
        roles_spec[role] = {
            "owner": owners[method.owner],
            "super": _normalize_sig_type(method.super, owners, rv_adapter),
            "params": _normalize_descriptor(method.params, owners, rv_adapter),
            "ret": _normalize_descriptor(method.ret, owners, rv_adapter),
            "static": method.static,
            "constructor": method.name in ("<init>", "<clinit>"),
            "required_strings": req_strings,
            "linked_roles": linked_roles,
        }
        if role in SKELETON_ROLES:
            skeletons[role] = _normalize_skeleton(method, owners, role_methods, rv_adapter)
        else:
            roles_spec[role]["framework_calls_present"] = sorted(set(fw_calls))

    api_spec = {}
    for role, method in sorted(apis.items()):
        api_spec[role] = {
            "name": method.name,
            "params": _normalize_descriptor(method.params, owners, rv_adapter),
            "ret": _normalize_descriptor(method.ret, owners, rv_adapter),
            "public_virtual": ("public" in method.head.split() and not method.static),
        }

    invariants = _extract_relational_invariants(tree, found)
    return {
        "roles": roles_spec,
        "skeletons": skeletons,
        "public_api": api_spec,
        "invariants": invariants,
    }


def _verify_contract(actual, expected):
    require(actual.get("invariants") == expected.get("invariants"),
            "Security UI relational invariants differ; review required")
    require(actual.get("public_api") == expected.get("public_api"),
            "Security UI public Preference API contract differs; review required")
    require(actual.get("skeletons") == expected.get("skeletons"),
            "Security UI gate/sink normalized instruction skeleton differs; review required")
    exp_roles = expected.get("roles", {})
    act_roles = actual.get("roles", {})
    require(set(act_roles) == set(exp_roles), "Security UI semantic role set differs")
    for role, exp in exp_roles.items():
        act = act_roles[role]
        for key in ("owner", "super", "params", "ret", "static", "constructor", "required_strings"):
            require(act.get(key) == exp.get(key),
                    f"Security UI role {role} metadata/{key} differs; review required")
        require(set(exp.get("linked_roles", ())) <= set(act.get("linked_roles", ())),
                f"Security UI role {role} lost required linked role calls")
        if "framework_calls_present" in exp:
            require(set(exp["framework_calls_present"]) <= set(act.get("framework_calls_present", ())),
                    f"Security UI role {role} lost required framework API calls")


def _sub_once(text, pattern, replacement, label):
    matches = list(re.finditer(pattern, text, re.M))
    require(len(matches) == 1, label + ": expected one instruction")
    return re.sub(pattern, replacement, text, count=1, flags=re.M)


def _constant(method, old, new, label):
    return _sub_once(method.text, r"(?m)^(\s*const/16 [vp]\d+, )" + old + r"\s*$",
                     lambda m: m[1] + new, label)


def _inject_entry(method, instruction):
    return _sub_once(method.text, r"^(\s*\.(?:locals|registers) \d+[^\n]*\n)",
                     lambda m: m[1] + "\n    " + instruction + "\n", "entry allocation")


def _new(plan, owner, signature, text, file):
    identity = owner + "->" + signature
    require(identity not in plan.tree.by_id, "Generated method already exists without state: " + identity)
    plan.changes.append({"rule": "security-ui-helper", "identity": identity, "file": file,
                         "action": "generated-display-helper", "before": None, "after": text})


def _home_helper(owners):
    checks = []
    for owner in owners:
        checks.extend(["    instance-of v1, v0, " + owner, "    if-nez v1, :home"])
    return """.class public final Lorg/oneplus13/port/securityui/HomeScoreDisplay;
.super Ljava/lang/Object;

.method public static render(Landroid/widget/TextView;Ljava/lang/CharSequence;)V
    .locals 2
    invoke-virtual {p0}, Landroid/view/View;->getParent()Landroid/view/ViewParent;
    move-result-object v0
    :again
    if-eqz v0, :ordinary
""" + "\n".join(checks) + """
    invoke-interface {v0}, Landroid/view/ViewParent;->getParent()Landroid/view/ViewParent;
    move-result-object v0
    goto :again
    :home
    const-string p1, "100"
    :ordinary
    invoke-virtual {p0, p1}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V
    return-void
.end method
"""


def build(tree):
    found = locate(tree)
    apis = public_api(tree, found)
    actual = semantic_contract(tree, found, apis)
    contract_file = Path(__file__).with_name(CONTRACT)
    require(contract_file.is_file() and not contract_file.is_symlink(), "Security UI reviewed contract missing")
    contract = json.loads(contract_file.read_text(encoding="utf-8"))
    require(contract.get("schema") == CONTRACT_SCHEMA and contract.get("package") == PACKAGE,
            "Security UI contract identity mismatch")
    _verify_contract(actual, contract.get("contract", {}))

    plan = Plan(tree)
    for role in SIDEBAR_TEN_ROLES:
        m = found[role]
        plan.add(role, m, _constant(m, "0xa", "0x32", role), "sidebar-limit-50")
    for role in SIDEBAR_SIXTEEN_ROLES:
        m = found[role]
        plan.add(role, m, _constant(m, "0x10", "0x32", role), "sidebar-limit-50")
    m = found["permission_length"]
    plan.add("permission-zero-countdown", m, _constant(m, "0xa", "0x0", "permission length"), "skip-wait-keep-consent")
    m = found["permission_render"]
    plan.add("permission-zero-restored-countdown", m, _inject_entry(m, "const/16 p1, 0x0"), "skip-wait-keep-consent")
    m = found["permission_data"]
    counter = one(linked(tree, m, owner=found["permission_create"].owner, params="", ret="I"),
                  "initial permission countdown reader")
    pattern = (r"(invoke-virtual \{[vp]\d+\}, " + re.escape(counter.identity) +
               r"\s+move-result (?P<reg>[vp]\d+)\s*\n)")
    plan.add("permission-zero-initial-restored-countdown", m,
             _sub_once(m.text, pattern, lambda x: x[1] + "\n    const/16 " + x["reg"] + ", 0x0\n",
                       "initial permission count"), "skip-wait-keep-consent")
    m = found["score_render"]
    pattern = r"^(\s*)invoke-virtual (\{[^}]+\}), " + re.escape(TEXT + "->setText(" + SEQ + ")V") + r"\s*$"
    replacement = lambda match: match[1] + "invoke-static " + match[2] + ", " + SCORE_HELPER + "->render(" + TEXT + SEQ + ")V"
    plan.add("homepage-score-display-100", m, _sub_once(m.text, pattern, replacement, "score sink"), "homepage-text-only-100")
    m = found["battery_page"]
    selected_fields = {}
    for key in RETAINED_BATTERY_KEYS:
        match = one(re.finditer(r'const-string(?:/jumbo)? [vp]\d+, "' + key +
                                r'".*?iput-object [vp]\d+, [vp]\d+, (L[^;]+;->[^:\s]+:L[^;]+;)', m.body, re.S),
                    key + " binding")
        selected_fields[key] = match[1]
    text = m.text
    for key, field in selected_fields.items():
        pattern = (r"(iget-object (?P<reg>[vp]\d+), [vp]\d+, " + re.escape(field) + r"\s+)" +
                   r"invoke-virtual \{(?P<group>[vp]\d+), (?P=reg)\}, Landroidx/preference/PreferenceGroup;->removePreference\(Landroidx/preference/Preference;\)Z")
        text = _sub_once(text, pattern, lambda x: x[1] + "nop", key + " removal")
    plan.add("retain-battery-information-rows", m, text, "display-row-retention")
    page = m.owner
    page_file = m.path.relative_to(tree.root).as_posix()
    for name, action in (("onResume", "start"), ("onPause", "stop")):
        lifecycle = (f".method public {name}()V\n    .locals 0\n"
                     f"    invoke-super {{p0}}, {m.super}->{name}()V\n"
                     f"    invoke-static {{p0}}, {HELPER}->{action}({OBJ})V\n"
                     f"    return-void\n.end method")
        _new(plan, page, name + "()V", lifecycle, page_file)
    destroy = found["battery_destroy"]
    plan.add("battery-display-destroy-cleanup", destroy,
             _inject_entry(destroy, f"invoke-static {{p0}}, {HELPER}->stop({OBJ})V"), "display-lifecycle-cleanup")
    plan.generated_files = {}
    dex_refs = {cls_path.relative_to(tree.root).parts[0]: set() for cls_path, _ in tree.classes.values()}
    for m_item in tree.methods:
        droot = m_item.path.relative_to(tree.root).parts[0]
        refs = dex_refs[droot]
        refs.add(m_item.identity)
        refs.update(m_item.calls)
    dex = m.path.relative_to(tree.root).parts[0]
    if len(dex_refs.get(dex, ())) > 64000:
        dex = min(dex_refs, key=lambda d: (len(dex_refs[d]), d))
    template_dir = Path(__file__).with_name("templates") / "battery"
    templates = sorted(template_dir.rglob("*.smali"))
    require(len(templates) == 4, "Battery generated template class set differs")
    text_name = found["battery_text_ctor"].owner[1:-1].replace("/", ".")
    for file in templates:
        content = file.read_text(encoding="utf-8").replace("MIO_REVIEW_TEXT_PREFERENCE", text_name)
        owner = CLASS_RE.search(content)[1]
        require(owner not in tree.classes, "Battery helper exists without state")
        rel = dex + "/" + owner[1:-1] + ".smali"
        plan.generated_files[rel] = content
    content = _home_helper([found[f"home_frame_{i}"].owner for i in range(5)])
    rel = dex + "/" + SCORE_HELPER[1:-1] + ".smali"
    require(SCORE_HELPER not in tree.classes, "Home helper exists without state")
    plan.generated_files[rel] = content
    for rel, content in plan.generated_files.items():
        owner = CLASS_RE.search(content)[1]
        for match in METHOD_RE.finditer(content):
            _new(plan, owner, match["head"].split()[-1], match[0], rel)
    changed = {c["identity"] for c in plan.changes}
    witness_methods = {m.identity: m for m in list(found.values()) + list(apis.values())}
    plan.witnesses = [{"class": m.owner, "signature": m.signature, "exact": m.text}
                      for identity, m in sorted(witness_methods.items()) if identity not in changed]
    plan.notes = [
        "Battery page display only: node-backed capacity, temperature, cycle/date, current/voltage; power requires both BCC cell readings. Missing values display --. No health/remaining-time recalculation, node writes or permission changes.",
        "Explicit permission acknowledgement, checkbox, real click listeners and activity result paths remain. Only the ten-second InterceptPermissionFragment wait is removed; other confirmation and authentication flows are unchanged.",
        "Homepage score text is 100 only inside the five semantically rediscovered content frames. Actual score fields, result lists, animation lifecycle, local completion and risk/status text remain.",
        "Sidebar edit slots, add/remove gates, caption and pin transition limit are 50. Original user/profile-id 10 values in the application loader are preserved.",
        "Complete reviewed own-class callees and field declarations preserve register allocation, operands, branches, exceptions and side effects. Unknown code or ambiguous locators fail before writes. APK build/sign/version handling remains parent-owned.",
    ]
    return plan


def apply(decoded, tree=None):
    decoded = Path(decoded).resolve()
    require(_manifest_package(decoded) == PACKAGE, "Wrong package for Security UI")
    state_path = decoded / STATE
    require(not state_path.is_symlink(), "Security UI state cannot be a symlink")
    own_tree = tree is None
    if own_tree:
        tree = Tree(decoded)
    if state_path.exists():
        from fresh_evidence import _remap_state, _generic_replay
        state = json.loads(state_path.read_text(encoding="utf-8"))
        require(state.get("version") == VERSION and state.get("profile") == PROFILE
                and state.get("package") == PACKAGE, "Security UI state identity mismatch")
        return _generic_replay(tree, sys.modules[__name__], "build", _remap_state(state, tree))
    plan = build(tree)
    replacements = {}
    for change in plan.changes:
        if change["before"] is None:
            continue
        method = tree.by_id[change["identity"]]
        require(not method.path.is_symlink(), "Security UI target cannot be a symlink")
        replacements.setdefault(method.path, []).append((method.start, method.end, change["after"]))
    outputs = {}
    for path, changes in replacements.items():
        content = tree.files[path]
        for start, end, text in sorted(changes, reverse=True):
            content = content[:start] + text + content[end:]
        outputs[path] = content
    for change in plan.changes:
        if change["before"] is not None or change["file"] in plan.generated_files:
            continue
        path = decoded / change["file"]
        outputs[path] = outputs.get(path, tree.files[path]).rstrip() + "\n\n" + change["after"] + "\n"
    for rel, content in plan.generated_files.items():
        outputs[decoded / rel] = content
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        if not own_tree:
            tree.update_file(path, content)
    state = {"version": VERSION, "profile": PROFILE, "package": PACKAGE, "changes": plan.changes,
             "notes": plan.notes, "witnesses": plan.witnesses, "generated_files": plan.generated_files}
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
