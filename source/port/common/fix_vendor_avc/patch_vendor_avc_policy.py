#!/usr/bin/env python3
"""Patch evidence-backed vendor SELinux rules and runtime contexts."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "selinux_merge"))
import selinux_merge as SELINUX_MERGER


BEGIN_MARKER = ";; BEGIN common/fix_vendor_avc evidence-backed rules"
END_MARKER = ";; END common/fix_vendor_avc evidence-backed rules"
UNIFIED_BEGIN_MARKER = ";; BEGIN common/selinux_merge managed policy"
UNIFIED_END_MARKER = ";; END common/selinux_merge managed policy"

# These are deliberately narrow labels.  In particular, the UFS nodes are
# not given the generic ``device`` type and LUN4 is kept on its existing
# dedicated label by the character class below.
CONTEXT_OVERRIDES = (
    ("/dev/0:0:0:[0-35]", "u:object_r:vendor_bsg_device:s0"),
    ("/vendor/bin/qguard", "u:object_r:qsguard_exec:s0"),
)
# Xiaomi's source policy labels these refresh-rate properties with display
# types that do not exist in the target vendor policy.  Relabel only the
# observed MI-SF/DFPS namespaces to the target's existing vendor display type;
# adding direct access to vendor_default_prop would violate the platform
# neverallow during split-policy compilation.
PROPERTY_CONTEXT_LABEL = "u:object_r:vendor_display_prop:s0"
PROPERTY_CONTEXT_RULES = (
    ("ro.vendor.mi_sf.", True),
    ("vendor.mi_sf.", True),
    ("persist.vendor.mi_sf.", True),
    ("ro.vendor.fps.", True),
    ("ro.vendor.dfps.", True),
    ("persist.vendor.dfps.", True),
    ("persist.vendor.disable_idle_fps", False),
    ("persist.vendor.disable_idle_fps.threshold", False),
)


# Xiaomi/AOSP optional donor domains, properties, services, and historical SDK
# compatibility app domains referenced by evidence/audit fragments.  If a future
# donor OTA drops or consolidates one of these optional domains, rules naming it
# must be omitted cleanly before CIL merge so secilc never fails at first boot;
# missing core vendor/HAL/platform types still fail closed at build time.
OPTIONAL_DONOR_TYPES = frozenset(
    {
        "abreuse_prop",
        "adaptive_haptics_prop",
        "adb_timeout_prop",
        "adbd_tradeinmode_prop",
        "aiseal_prop",
        "cameramind_app",
        "crosvm_exec",
        "crosvm_vu_fs_exec",
        "crosvm_vu_snd_exec",
        "data_log_stability_file",
        "early_virtmgr_exec",
        "fd_server_exec",
        "hyperos_cust_feature_resolve_service",
        "hypsys_ssi_default",
        "mcd_data_file",
        "migt_file",
        "misight_app",
        "mqs_service",
        "qsguard",
        "temp_apk_data_file",
        "theme",
        "updater",
        "vendor_frc_prop",
        "vendor_mi_bt_logcat_prop",
        "vendor_mm_mi_prop",
        "vendor_turbosched_prop",
        "vendor_video_mi_prop",
    }
)
OPTIONAL_SDK_COMPAT_RE = re.compile(
    r"^(?:untrusted_app|platform_app|priv_app|system_app|mediaprovider_app|"
    r"ephemeral_app|isolated_app|isolated_compute_app|sdk_sandbox_audit)_[0-9]+$"
)
_DECLARED_CIL_SYMBOL_RE = re.compile(
    r"\(\s*(?:type|typeattribute|typealias)\s+([A-Za-z0-9_]+)\s*\)"
)


class PolicyError(ValueError):
    """Raised when the target policy is not safe to patch deterministically."""


def is_optional_donor_type(symbol: str) -> bool:
    return (
        symbol in OPTIONAL_DONOR_TYPES
        or OPTIONAL_SDK_COMPAT_RE.fullmatch(symbol) is not None
    )


def collect_declared_cil_symbols(policy_text: str) -> set[str]:
    uncommented = re.sub(r";[^\n]*", "", policy_text)
    return set(_DECLARED_CIL_SYMBOL_RE.findall(uncommented))


def guard_bundle_policy_fragment(
    fragment: str,
    api_version: str,
    declared_policies: tuple[str, ...] | list[str] = (),
    *,
    precollected_symbols: set[str] | None = None,
) -> tuple[str, list[str]]:
    """Verify CIL fragment types against split policy and omit absent optional donor rules."""

    try:
        expanded = SELINUX_MERGER.expand_fragment_template(fragment, api_version)
        statements = SELINUX_MERGER.split_cil_statements(expanded)
    except SELINUX_MERGER.MergeError as error:
        raise PolicyError(str(error)) from error

    declared = (
        set(precollected_symbols)
        if precollected_symbols is not None
        else set().union(*(collect_declared_cil_symbols(p) for p in declared_policies))
    )
    declared.update(collect_declared_cil_symbols(expanded))

    replacements: list[tuple[int, int, str]] = []
    omitted_symbols: list[str] = []
    seen_omitted: set[str] = set()

    def record_omitted(symbols: list[str]) -> None:
        for sym in symbols:
            if sym not in seen_omitted:
                seen_omitted.add(sym)
                omitted_symbols.append(sym)

    def drop_span(start: int, end: int) -> tuple[int, int, str]:
        if end < len(expanded) and expanded[end] == "\n":
            end += 1
        elif end + 1 < len(expanded) and expanded[end : end + 2] == "\r\n":
            end += 2
        return start, end, ""

    for stmt in statements:
        try:
            head = SELINUX_MERGER.cil_head(stmt)
            tokens = SELINUX_MERGER.tokenize_cil(stmt.raw)
        except SELINUX_MERGER.MergeError as error:
            raise PolicyError(str(error)) from error

        if head == "typeattributeset":
            simple = SELINUX_MERGER.simple_typeattributeset(stmt)
            if simple is not None:
                attr, members = simple
                if attr not in declared:
                    if is_optional_donor_type(attr):
                        record_omitted([attr])
                        replacements.append(drop_span(stmt.start, stmt.end))
                        continue
                    raise PolicyError(
                        f"SELinux 片段引用了当前 split policy 缺失的必需属性：{attr}"
                    )
                kept_members: list[str] = []
                dropped_members: list[str] = []
                for member in members:
                    if member in declared:
                        kept_members.append(member)
                    elif is_optional_donor_type(member):
                        dropped_members.append(member)
                    else:
                        raise PolicyError(
                            f"SELinux 片段引用了当前 split policy 缺失的必需类型：{member}"
                        )
                if dropped_members:
                    record_omitted(dropped_members)
                    if not kept_members:
                        replacements.append(drop_span(stmt.start, stmt.end))
                    else:
                        replacements.append(
                            (
                                stmt.start,
                                stmt.end,
                                SELINUX_MERGER.make_typeattributeset(attr, kept_members),
                            )
                        )
                continue

            expr_syms = [
                tok
                for tok in [tokens[2], *tokens[4:-1]]
                if tok not in {"(", ")", "and", "or", "xor", "not", "all"}
            ]
            missing = [sym for sym in expr_syms if sym not in declared]
            if missing:
                required_missing = [
                    sym for sym in missing if not is_optional_donor_type(sym)
                ]
                if required_missing:
                    raise PolicyError(
                        "SELinux 片段引用了当前 split policy 缺失的必需类型："
                        f"{required_missing[0]}"
                    )
                record_omitted(missing)
                replacements.append(drop_span(stmt.start, stmt.end))
            continue

        refs: list[str] = []
        if head in {
            "allow",
            "allowx",
            "dontaudit",
            "dontauditx",
            "auditallow",
            "auditallowx",
        }:
            if len(tokens) < 5:
                raise PolicyError(f"CIL {head} 语句格式无效：{stmt.raw}")
            refs = [tok for tok in (tokens[2], tokens[3]) if tok != "self"]
        elif head == "typepermissive":
            if len(tokens) < 4:
                raise PolicyError(f"CIL typepermissive 语句格式无效：{stmt.raw}")
            refs = [tokens[2]]
        elif head == "roletype":
            if len(tokens) < 5:
                raise PolicyError(f"CIL roletype 语句格式无效：{stmt.raw}")
            refs = [tokens[3]]
        elif head == "typetransition":
            if len(tokens) < 7:
                raise PolicyError(f"CIL typetransition 语句格式无效：{stmt.raw}")
            refs = [tok for tok in (tokens[2], tokens[3], tokens[-2]) if tok != "self"]
        elif head == "typealiasactual":
            if len(tokens) < 5:
                raise PolicyError(f"CIL typealiasactual 语句格式无效：{stmt.raw}")
            refs = [tokens[2], tokens[3]]
        elif head == "genfscon":
            if len(tokens) > 7 and tokens[4] == "(":
                refs = [tokens[7]]

        missing = [sym for sym in refs if sym not in declared]
        if missing:
            required_missing = [
                sym for sym in missing if not is_optional_donor_type(sym)
            ]
            if required_missing:
                raise PolicyError(
                    "SELinux 片段引用了当前 split policy 缺失的必需类型："
                    f"{required_missing[0]}"
                )
            record_omitted(missing)
            replacements.append(drop_span(stmt.start, stmt.end))

    if not replacements:
        return expanded, omitted_symbols

    guarded = expanded
    for start, end, replacement in sorted(replacements, reverse=True):
        guarded = guarded[:start] + replacement + guarded[end:]
    return guarded, omitted_symbols


def render_rules(api_version: str) -> list[str]:
    return [
        f"(allow hal_allocator_default tee_device_{api_version} (chr_file (ioctl read write open)))",
        f"(allow hal_allocator_default servicemanager_{api_version} (binder (call transfer)))",
        "(allow hal_allocator_default hal_allocator_default (qipcrtr_socket (create)))",
        "(allow vendor_location vendor_location (qipcrtr_socket (create getattr read write)))",
        f"(allow occe_create servicemanager_{api_version} (binder (call)))",
        "(allow occe_create vendor_hal_qspmhal_default (binder (call)))",
        "(allow hal_nfc_default system_suspend (binder (call)))",
        "(allow system_suspend hal_nfc_default (binder (transfer)))",
        "(allow hal_graphics_composer_default vendor_smmu_proxy_device (chr_file (read open)))",
        f"(allow servicemanager_{api_version} vendor_hal_poweroptservice_qti (binder (call)))",
        "(allow init oppo_reserve_file (dir (getattr)))",
        "(allow vendor_init oppo_reserve_file (dir (search getattr setattr)))",
        "(allow engineer_vendor_daemon oppo_reserve_file (dir (search)))",
        "(allow mdm_feature oppo_reserve_file (dir (search)))",
        # rawdump is a symlink under /dev/block; vendor_init only needs the
        # setattr used by the init.qcom.rc chown/chmod actions.
        "(allow vendor_init vendor_logdump_partition (lnk_file (setattr)))",
        # QSPM client membership below supplies the canonical Binder contract;
        # retain this evidence-backed direct call without broadening its class.
        "(allow surfaceflinger vendor_hal_qspmhal_default (binder (call)))",
    ]


def render_attribute_extensions() -> list[str]:
    # The vendor policy's neverallow permits service lookup only to members of
    # vendor_hal_qspmhal_client.  Use that existing HAL contract for the three
    # callers observed in logcat instead of bypassing it with direct allows.
    return [
        "(typeattributeset vendor_hal_qspmhal_client (bootanim surfaceflinger occe_create))"
    ]


def render_statements(api_version: str) -> list[str]:
    return [*render_rules(api_version), *render_attribute_extensions()]


_IDENT_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_"
)


def contains_symbol(policy: str, symbol: str) -> bool:
    m = len(symbol)
    if m == 0:
        return False
    n = len(policy)
    start = 0
    while True:
        idx = policy.find(symbol, start)
        if idx < 0:
            return False
        before_ok = idx == 0 or policy[idx - 1] not in _IDENT_CHARS
        after_idx = idx + m
        after_ok = after_idx == n or policy[after_idx] not in _IDENT_CHARS
        if before_ok and after_ok:
            return True
        start = idx + 1


def contains_cil_statement(policy: str, statement: str) -> bool:
    """Match one CIL statement while allowing harmless whitespace changes."""

    stripped = statement.strip()
    if stripped in policy:
        return True
    tokens = re.split(r"\s+", stripped)
    pattern = r"\s+".join(re.escape(token) for token in tokens)
    return re.search(pattern, policy) is not None


def contains_typeattributeset_members(
    policy: str,
    attribute: str,
    required_members: tuple[str, ...],
) -> bool:
    """Check membership without requiring the target's other members/order."""

    matches = re.finditer(
        rf"\(typeattributeset\s+{re.escape(attribute)}\s+\(([^()]*)\)\)",
        policy,
    )
    members = set()
    for match in matches:
        tokens = set(match.group(1).split())
        if not tokens.intersection({"and", "or", "xor", "not", "all"}):
            members.update(tokens)
    return set(required_members).issubset(members)


def validate_property_context_policy(policy: str, api_version: str) -> None:
    property_type = "vendor_display_prop"
    if not contains_cil_statement(policy, f"(type {property_type})"):
        raise PolicyError(f"目标 vendor CIL 缺少属性标签类型：{property_type}")

    versioned_domains = (
        f"surfaceflinger_{api_version}",
        f"system_server_{api_version}",
        f"system_app_{api_version}",
    )
    required_statements = tuple(
        f"(allow {domain} {property_type} "
        "(file (read getattr map open)))"
        for domain in versioned_domains
    )
    for statement in required_statements:
        if not contains_cil_statement(policy, statement):
            raise PolicyError(f"目标 vendor CIL 缺少属性标签配套权限：{statement}")


def validate_symbols(
    policy: str,
    platform_policy: str,
    versioned_policy: str,
    api_version: str,
    system_ext_policy: str = "",
) -> None:
    for symbol in (
        "vendor_location",
        "occe_create",
        "vendor_hal_qspmhal_default",
        "vendor_hal_qspmhal_client",
        "vendor_hal_qspmhal_service",
        "hal_nfc_default",
        "hal_graphics_composer_default",
        "vendor_smmu_proxy_device",
        "vendor_hal_poweroptservice_qti",
        "engineer_vendor_daemon",
        "mdm_feature",
        "vendor_logdump_partition",
    ):
        if not contains_symbol(policy, symbol):
            raise PolicyError(f"目标 vendor CIL 缺少 AVC 规则所需类型：{symbol}")

    if not contains_symbol(platform_policy, "hal_allocator_default"):
        raise PolicyError("plat_sepolicy.cil 缺少 hal_allocator_default")
    if not contains_symbol(platform_policy, "system_suspend"):
        raise PolicyError("plat_sepolicy.cil 缺少 system_suspend")
    for symbol in (
        f"tee_device_{api_version}",
        f"servicemanager_{api_version}",
        "init",
        "vendor_init",
        "bootanim",
        "surfaceflinger",
        "oppo_reserve_file",
    ):
        if not contains_symbol(versioned_policy, symbol):
            raise PolicyError(f"plat_pub_versioned.cil 缺少当前 API 类型：{symbol}")
    if not any(
        contains_symbol(candidate, "qsguard_exec")
        for candidate in (system_ext_policy, platform_policy, versioned_policy, policy)
    ):
        raise PolicyError("split SELinux policy 缺少 qsguard_exec")


def build_fragment(api_version: str) -> str:
    return "\n".join([BEGIN_MARKER, *render_statements(api_version), END_MARKER])


def build_fragment_body(api_version: str) -> str:
    """Return only this patch's statements for the unified merge interface."""

    return "\n".join(render_statements(api_version)) + "\n"


def _marker_lines(policy: str, marker: str) -> list[int]:
    """Return marker line indexes, ignoring marker text in other comments."""

    return [
        index
        for index, line in enumerate(policy.splitlines())
        if line == marker
    ]


def _replace_managed_fragment(policy: str, fragment: str) -> str:
    """Replace one complete managed block, including an older rule revision."""

    lines = policy.splitlines(keepends=True)
    begin_indexes = [
        index for index, line in enumerate(lines) if line.rstrip("\r\n") == BEGIN_MARKER
    ]
    end_indexes = [
        index for index, line in enumerate(lines) if line.rstrip("\r\n") == END_MARKER
    ]
    if not begin_indexes and not end_indexes:
        return policy.rstrip("\n") + "\n\n" + fragment + "\n"
    if len(begin_indexes) != 1 or len(end_indexes) != 1:
        raise PolicyError("AVC 补丁边界标记不完整或重复")
    begin_index = begin_indexes[0]
    end_index = end_indexes[0]
    if end_index < begin_index:
        raise PolicyError("AVC 补丁边界标记顺序错误")
    prefix = "".join(lines[:begin_index])
    suffix = "".join(lines[end_index + 1 :])
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    return prefix + fragment + "\n" + suffix


def patch_policy(
    policy: str,
    platform_policy: str,
    versioned_policy: str,
    api_version: str,
    system_ext_policy: str = "",
) -> str:
    validate_symbols(
        policy,
        platform_policy,
        versioned_policy,
        api_version,
        system_ext_policy,
    )
    fragment = build_fragment(api_version)
    begin_indexes = _marker_lines(policy, BEGIN_MARKER)
    end_indexes = _marker_lines(policy, END_MARKER)
    if not begin_indexes and not end_indexes:
        unified_begin_indexes = _marker_lines(policy, UNIFIED_BEGIN_MARKER)
        unified_end_indexes = _marker_lines(policy, UNIFIED_END_MARKER)
        if unified_begin_indexes or unified_end_indexes:
            if len(unified_begin_indexes) != 1 or len(unified_end_indexes) != 1:
                raise PolicyError("统一 SELinux policy 边界标记不完整或重复")
            missing = [
                statement
                for statement in render_rules(api_version)
                if not contains_cil_statement(policy, statement)
            ]
            if not contains_typeattributeset_members(
                policy,
                "vendor_hal_qspmhal_client",
                ("bootanim", "surfaceflinger", "occe_create"),
            ):
                missing.append(render_attribute_extensions()[0])
            if missing:
                raise PolicyError(
                    "统一 SELinux policy 缺少 AVC 规则：" + missing[0]
                )
            return policy
        for statement in render_statements(api_version):
            if statement in policy.splitlines():
                raise PolicyError(
                    f"目标 CIL 已存在未受补丁管理的 AVC 策略语句：{statement}"
                )
    return _replace_managed_fragment(policy, fragment)


def _context_key(path: str) -> str:
    """Normalize the harmless backslash differences used by file_contexts."""

    return path.replace("\\", "")


def _context_matches_override(path: str, override_path: str) -> bool:
    """Match exact paths while also recognizing the common escaped spelling."""

    normalized = _context_key(path)
    normalized_override = _context_key(override_path)
    if normalized == normalized_override:
        return True
    # The BSG entry is deliberately a character class.  Do not treat the
    # existing dedicated LUN4 rule as an override target.
    if override_path == "/dev/0:0:0:[0-35]":
        return normalized in {f"/dev/0:0:0:{index}" for index in (0, 1, 2, 3, 5)}
    return False


def patch_contexts(
    contexts: str,
    vendor_policy: str = "",
    system_ext_policy: str = "",
    *,
    include_device_nodes: bool = True,
    extra_policy: str = "",
) -> str:
    """Apply the two exact runtime labels and remain idempotent.

    Existing entries for the same normalized path are replaced.  Duplicate
    active entries are rejected because their precedence would depend on the
    file-context compiler rather than this patch.
    """

    if include_device_nodes and not contains_symbol(vendor_policy, "vendor_bsg_device"):
        raise PolicyError("目标 vendor CIL 缺少 vendor_bsg_device")
    if not any(
        contains_symbol(candidate, "qsguard_exec")
        for candidate in (system_ext_policy, vendor_policy, extra_policy)
    ):
        raise PolicyError("split SELinux policy 缺少 qsguard_exec")

    lines = contexts.splitlines(keepends=True)
    overrides = CONTEXT_OVERRIDES if include_device_nodes else CONTEXT_OVERRIDES[1:]
    override_by_key = {_context_key(path): (path, label) for path, label in overrides}
    occurrences: dict[str, list[int]] = {key: [] for key in override_by_key}
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) < 2:
            raise PolicyError(f"file_contexts 条目格式无效（第 {index + 1} 行）")
        for key, (override_path, _) in override_by_key.items():
            if _context_matches_override(fields[0], override_path):
                occurrences[key].append(index)

    for key, indexes in occurrences.items():
        if len(indexes) > 1:
            raise PolicyError(f"file_contexts 存在重复覆盖路径：{override_by_key[key][0]}")

    newline = "\n"
    # A context file may express a path as a regular expression.  The exact
    # override key is intentionally normalized only for matching; preserve
    # the selected entry's path spelling when replacing an existing line.
    existing_paths: dict[str, str] = {}
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        for override_key, (override_path, _) in override_by_key.items():
            if _context_matches_override(fields[0], override_path):
                existing_paths[override_key] = fields[0]
    for key, (path, label) in override_by_key.items():
        replacement_path = existing_paths.get(key, path)
        replacement = f"{replacement_path} {label}{newline}"
        if occurrences[key]:
            lines[occurrences[key][0]] = replacement
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
            lines.append(replacement)
    return "".join(lines)


def patch_property_contexts(
    property_contexts: str,
    vendor_policy: str,
    api_version: str,
    extra_policy: str = "",
) -> str:
    """Relabel only the MI-SF/DFPS keys and prefixes proven necessary on the device.

    A single existing entry for each managed key is replaced.  A more specific
    entry under a managed wildcard keeps its label when the actual split
    policy supplies the required read contract; otherwise it is rejected.  Broader platform/vendor
    fallback prefixes remain untouched and are safely overridden by the longer
    keys.
    """

    validate_property_context_policy(vendor_policy, api_version)

    split_policy = vendor_policy + "\n" + extra_policy

    def readable_existing_label(label: str) -> bool:
        match = re.fullmatch(r"u:object_r:([A-Za-z0-9_]+):s0", label)
        if not match:
            return False
        target = match.group(1)
        if not contains_cil_statement(split_policy, f"(type {target})"):
            return False
        def reads(domain: str) -> bool:
            return contains_cil_statement(
                split_policy, f"(allow {domain} {target} (file (read getattr map open)))")
        return reads("domain") or all(
            reads(domain) or reads(f"{domain}_{api_version}")
            for domain in ("surfaceflinger", "system_server", "system_app")
        )

    lines = property_contexts.splitlines(keepends=True)
    occurrences: dict[str, list[int]] = {
        key: [] for key, _ in PROPERTY_CONTEXT_RULES
    }
    relevant_entries: dict[tuple[str, str], int] = {}
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) < 2:
            raise PolicyError(
                f"property_contexts 条目格式无效（第 {index + 1} 行）"
            )
        key, label = fields[:2]
        operation = fields[2] if len(fields) > 2 else "prefix"
        if operation not in {"exact", "prefix"}:
            raise PolicyError(f"property_contexts 匹配操作无效：{key} {operation}")
        matching_rules = tuple(
            (rule_key, is_prefix)
            for rule_key, is_prefix in PROPERTY_CONTEXT_RULES
            if (key.startswith(rule_key) if is_prefix else key == rule_key)
        )
        if not matching_rules:
            continue
        selector = (key, operation)
        previous_index = relevant_entries.setdefault(selector, index)
        if previous_index != index:
            raise PolicyError(f"property_contexts 存在重复属性键：{key} {operation}")
        for rule_key, is_prefix in matching_rules:
            rule_operation = "prefix" if is_prefix else "exact"
            if key == rule_key and operation == rule_operation:
                occurrences[rule_key].append(index)
            elif not is_prefix:
                # An exact override must leave the broader legacy/prefix
                # selector intact; it still labels different properties.
                continue
            elif label != PROPERTY_CONTEXT_LABEL and not readable_existing_label(label):
                raise PolicyError(
                    "property_contexts 存在覆盖受控前缀的更具体冲突条目："
                    f"{key}（前缀 {rule_key}）"
                )

    for rule_key, indexes in occurrences.items():
        if len(indexes) > 1:
            raise PolicyError(f"property_contexts 存在重复受控键：{rule_key}")

    newline = "\n"
    for rule_key, is_prefix in PROPERTY_CONTEXT_RULES:
        match_operation = "prefix" if is_prefix else "exact"
        value_type = ""
        if occurrences[rule_key]:
            fields = lines[occurrences[rule_key][0]].split()
            if len(fields) > 3:
                value_type = " " + " ".join(fields[3:])
        replacement = (
            f"{rule_key} {PROPERTY_CONTEXT_LABEL} {match_operation}{value_type}{newline}"
        )
        if occurrences[rule_key]:
            lines[occurrences[rule_key][0]] = replacement
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += newline
            lines.append(replacement)
    return "".join(lines)


def property_contexts_bundle_entries(fragment: str) -> dict[str, str]:
    """Parse one bundle with the merger's property selector and value rules."""

    overrides: dict[str, str] = {}
    for raw in fragment.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = SELINUX_MERGER.context_key("vendor_property_contexts", stripped)
        fields = stripped.split()
        if not re.fullmatch(r"u:object_r:[A-Za-z0-9_]+:s0", fields[1]):
            raise PolicyError(f"property_contexts bundle 标签无效：{stripped}")
        if key in overrides:
            raise PolicyError(f"property_contexts bundle 选择器重复：{key}")
        overrides[key] = " ".join(fields)
    if not overrides:
        raise PolicyError("property_contexts bundle 没有有效条目")
    return overrides


def validate_property_contexts_bundle(fragment: str, policy: str) -> None:
    for entry in property_contexts_bundle_entries(fragment).values():
        target = entry.split()[1].split(":")[2]
        if not contains_cil_statement(policy, f"(type {target})"):
            raise PolicyError(f"生成的 policy 缺少 property_contexts bundle 类型：{target}")


def verify_property_contexts_bundle(target: str, fragment: str) -> None:
    """Require exactly one matching selector with the complete bundle value."""

    filename = "vendor_property_contexts"
    expected = property_contexts_bundle_entries(fragment)
    occurrences: dict[str, list[tuple[str, ...]]] = {key: [] for key in expected}
    for raw in target.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = SELINUX_MERGER.context_key(filename, stripped)
        if key in occurrences:
            occurrences[key].append(SELINUX_MERGER.context_value(filename, stripped))
    for key, entry in expected.items():
        value = SELINUX_MERGER.context_value(filename, entry)
        if occurrences[key] != [value]:
            raise PolicyError(f"SELinux property context 未唯一应用或标签/类型不一致：{key}")


def merge_property_contexts_bundle(target: str, fragment: str) -> str:
    """Apply bundle assignments by property name and exact/prefix selector."""

    filename = "vendor_property_contexts"
    overrides = property_contexts_bundle_entries(fragment)

    # Validate conflicting target selectors before a bundle can replace them.
    # The shared merger owns deduplication and managed-block placement; only
    # the bundle's deliberate assignment override is supplied here.
    normalized, _, _, _ = SELINUX_MERGER.merge_contexts(target, "", filename)
    lines: list[str] = []
    remaining = dict(overrides)
    for raw in normalized.splitlines(keepends=True):
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            key = SELINUX_MERGER.context_key(filename, stripped)
            if key in overrides:
                raw = overrides[key] + "\n"
                remaining.pop(key, None)
        lines.append(raw)
    merged, _, _, _ = SELINUX_MERGER.merge_contexts(
        "".join(lines), "\n".join(remaining.values()), filename
    )
    return merged


def property_contexts_bundle_main(command: str, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="按属性选择器处理 SELinux bundle")
    parser.add_argument("--fragment", required=True, type=Path)
    if command in {"merge-property-contexts", "verify-property-contexts"}:
        parser.add_argument("--contexts", required=True, type=Path)
    if command == "merge-property-contexts":
        parser.add_argument("--output", required=True, type=Path)
    if command == "validate-property-contexts":
        parser.add_argument("--policy", required=True, action="append", type=Path)
    args = parser.parse_args(argv)
    try:
        SELINUX_MERGER.ensure_regular_file(args.fragment, "property_contexts bundle 输入")
        fragment = args.fragment.read_text(encoding="utf-8")
        if command == "property-context-keys":
            print("\n".join(property_contexts_bundle_entries(fragment)))
        elif command == "validate-property-contexts":
            for path in args.policy:
                SELINUX_MERGER.ensure_regular_file(path, "property_contexts policy 输入")
            validate_property_contexts_bundle(
                fragment, "\n".join(path.read_text(encoding="utf-8") for path in args.policy)
            )
        else:
            SELINUX_MERGER.ensure_regular_file(args.contexts, "property_contexts 目标输入")
            target = args.contexts.read_text(encoding="utf-8")
            if command == "verify-property-contexts":
                verify_property_contexts_bundle(target, fragment)
            else:
                merged = merge_property_contexts_bundle(target, fragment)
                if args.output.is_symlink() or (args.output.exists() and not args.output.is_file()):
                    raise PolicyError("property_contexts 合并输出不是普通文件")
                args.output.write_text(merged, encoding="utf-8", newline="\n")
    except (OSError, UnicodeError, PolicyError, SELINUX_MERGER.MergeError) as error:
        print(f"! vendor property_contexts bundle：{error}", file=sys.stderr)
        return 1
    return 0


def guard_policy_fragments_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="校验 SELinux CIL 片段类型并过滤已移除的可选来源类型规则"
    )
    parser.add_argument("--api-version", required=True)
    parser.add_argument("--policy", required=True, action="append", type=Path)
    parser.add_argument("--fragment", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--fragment-pair",
        nargs=2,
        action="append",
        default=[],
        metavar=("INPUT", "OUTPUT"),
    )
    args = parser.parse_args(argv)
    pairs: list[tuple[Path, Path]] = [
        (Path(src), Path(dst)) for src, dst in args.fragment_pair
    ]
    if (args.fragment is None) != (args.output is None):
        print("! guard-policy-fragments：--fragment 与 --output 必须成对指定", file=sys.stderr)
        return 1
    if args.fragment is not None and args.output is not None:
        pairs.append((args.fragment, args.output))
    if not pairs:
        print("! guard-policy-fragments：至少需要指定一组片段输入/输出", file=sys.stderr)
        return 1
    try:
        declared: set[str] = set()
        for policy_path in args.policy:
            SELINUX_MERGER.ensure_regular_file(policy_path, "SELinux split policy 输入")
            declared.update(
                collect_declared_cil_symbols(policy_path.read_text(encoding="utf-8"))
            )
        loaded_pairs: list[tuple[Path, Path, str]] = []
        for src_path, dst_path in pairs:
            SELINUX_MERGER.ensure_regular_file(src_path, "SELinux 片段输入")
            if dst_path.is_symlink() or (dst_path.exists() and not dst_path.is_file()):
                raise PolicyError(f"SELinux 片段输出不是普通文件：{dst_path}")
            raw_text = src_path.read_text(encoding="utf-8")
            expanded_decl = SELINUX_MERGER.expand_fragment_template(
                raw_text, args.api_version
            )
            declared.update(collect_declared_cil_symbols(expanded_decl))
            loaded_pairs.append((src_path, dst_path, raw_text))
        all_omitted: list[str] = []
        for _src_path, dst_path, raw_text in loaded_pairs:
            guarded, omitted = guard_bundle_policy_fragment(
                raw_text,
                args.api_version,
                precollected_symbols=declared,
            )
            for sym in omitted:
                if sym not in all_omitted:
                    all_omitted.append(sym)
            dst_path.write_text(guarded, encoding="utf-8", newline="\n")
        if all_omitted:
            print(
                "ℹ️ SELinux 片段已跳过当前 ROM 未提供的可选来源类型："
                + ", ".join(all_omitted),
                file=sys.stderr,
            )
    except (OSError, UnicodeError, PolicyError, SELINUX_MERGER.MergeError) as error:
        print(f"! vendor SELinux 片段守护：{error}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("--platform-policy", required=True, type=Path)
    parser.add_argument("--versioned-policy", required=True, type=Path)
    parser.add_argument("--system-ext-policy", type=Path)
    parser.add_argument("--contexts", type=Path)
    parser.add_argument("--property-contexts", type=Path)
    parser.add_argument(
        "--qguard-only",
        action="store_true",
        help="只写入 qguard 标签（用于分区打包 metadata，不写运行时设备节点模式）",
    )
    parser.add_argument("--api-version", required=True)
    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument("--output", type=Path)
    output_group.add_argument(
        "--fragment-output",
        type=Path,
        help="只输出本补丁的 CIL 规则片段，不直接修改目标 policy",
    )
    output_group.add_argument("--check", action="store_true")
    parser.add_argument("--contexts-output", type=Path)
    parser.add_argument("--property-contexts-output", type=Path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not re.fullmatch(r"[0-9]+", args.api_version):
        print("! AVC policy API 版本格式无效", file=sys.stderr)
        return 1
    if args.contexts_output is not None and args.contexts is None:
        print("! 指定 contexts-output 时必须同时指定 contexts", file=sys.stderr)
        return 1
    if args.property_contexts_output is not None and args.property_contexts is None:
        print(
            "! 指定 property-contexts-output 时必须同时指定 property-contexts",
            file=sys.stderr,
        )
        return 1
    if args.check and (
        args.contexts_output is not None
        or args.property_contexts_output is not None
    ):
        print("! check 不能同时指定 contexts 输出", file=sys.stderr)
        return 1
    if args.fragment_output is not None and (
        args.contexts is not None
        or args.property_contexts is not None
        or args.contexts_output is not None
        or args.property_contexts_output is not None
    ):
        print("! fragment-output 不能同时处理 contexts", file=sys.stderr)
        return 1
    try:
        policy = args.policy.read_text(encoding="utf-8")
        platform_policy = args.platform_policy.read_text(encoding="utf-8")
        versioned_policy = args.versioned_policy.read_text(encoding="utf-8")
        system_ext_policy = (
            args.system_ext_policy.read_text(encoding="utf-8")
            if args.system_ext_policy is not None
            else ""
        )
        if args.fragment_output is not None:
            validate_symbols(
                policy,
                platform_policy,
                versioned_policy,
                args.api_version,
                system_ext_policy,
            )
            if args.fragment_output.is_symlink():
                raise PolicyError("fragment-output 不能是符号链接")
            args.fragment_output.write_text(
                build_fragment_body(args.api_version),
                encoding="utf-8",
                newline="\n",
            )
            return 0

        patched = patch_policy(
            policy,
            platform_policy,
            versioned_policy,
            args.api_version,
            system_ext_policy,
        )
        patched_contexts = None
        original_contexts = None
        if args.contexts is not None:
            original_contexts = args.contexts.read_text(encoding="utf-8")
            patched_contexts = patch_contexts(
                original_contexts,
                policy,
                system_ext_policy,
                include_device_nodes=not args.qguard_only,
                extra_policy=platform_policy + "\n" + versioned_policy,
            )
        patched_property_contexts = None
        original_property_contexts = None
        if args.property_contexts is not None:
            original_property_contexts = args.property_contexts.read_text(
                encoding="utf-8"
            )
            patched_property_contexts = patch_property_contexts(
                original_property_contexts,
                policy,
                args.api_version,
                platform_policy + "\n" + versioned_policy + "\n" + system_ext_policy,
            )
        if args.check:
            if patched != policy:
                raise PolicyError("目标 CIL 尚未完整应用 AVC 规则片段")
            if original_contexts is not None and patched_contexts != original_contexts:
                raise PolicyError("目标 file_contexts 尚未完整应用 AVC 标签")
            if (
                original_property_contexts is not None
                and patched_property_contexts != original_property_contexts
            ):
                raise PolicyError(
                    "目标 property_contexts 尚未完整应用 MI-SF 属性标签"
                )
        else:
            if args.output is not None:
                args.output.write_text(patched, encoding="utf-8", newline="\n")
            if args.contexts_output is not None:
                if patched_contexts is None:
                    raise PolicyError("指定 contexts-output 时必须同时指定 contexts")
                args.contexts_output.write_text(
                    patched_contexts, encoding="utf-8", newline="\n"
                )
            if args.property_contexts_output is not None:
                if patched_property_contexts is None:
                    raise PolicyError(
                        "指定 property-contexts-output 时必须同时指定 property-contexts"
                    )
                args.property_contexts_output.write_text(
                    patched_property_contexts, encoding="utf-8", newline="\n"
                )
            if (
                args.output is None
                and args.contexts_output is None
                and args.property_contexts_output is None
            ):
                raise PolicyError(
                    "必须指定 output、contexts-output、property-contexts-output 或 check"
                )
    except (OSError, UnicodeError, PolicyError) as error:
        print(f"! vendor AVC policy：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in {
        "merge-property-contexts", "verify-property-contexts",
        "validate-property-contexts", "property-context-keys",
    }:
        raise SystemExit(property_contexts_bundle_main(sys.argv[1], sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in {
        "guard-policy-fragment", "guard-policy-fragments",
    }:
        raise SystemExit(guard_policy_fragments_main(sys.argv[2:]))
    raise SystemExit(main())
