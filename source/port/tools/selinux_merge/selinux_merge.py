#!/usr/bin/env python3
"""Generic, source-aware SELinux merge interface for a final vendor tree.

The final vendor tree is authoritative.  When generated ``base_typeattr``
expressions are identical, CIL can be merged conservatively.  When they differ,
the source CIL is not safe to transplant; the interface instead imports only
context entries whose SELinux type already exists in the final vendor policy.

This module deliberately contains no device AVC rules.  A caller-specific
patch (currently ``common/fix_vendor_avc``) owns those rules and invokes this
interface as one stage of its transaction.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


CONTEXT_FILES = (
    "vendor_file_contexts",
    "vendor_hwservice_contexts",
    "vendor_keystore2_key_contexts",
    "vendor_property_contexts",
    "vendor_seapp_contexts",
    "vendor_service_contexts",
    "vendor_tee_service_contexts",
    "vndservice_contexts",
)
VERSION_FILES = (
    "plat_sepolicy_vers.txt",
    "genfs_labels_version.txt",
)
BASE_TYPEATTR_RE = re.compile(r"^base_typeattr_[0-9]+(?:_[A-Za-z0-9]+)?$")
NAMED_CIL_HEADS = {
    "boolean",
    "category",
    "class",
    "common",
    "role",
    "sensitivity",
    "sid",
    "tunable",
    "type",
    "typeattribute",
    "typealias",
    "userattribute",
    "user",
}


class MergeError(ValueError):
    """Raised when two policies cannot safely be combined."""


# Every policy fragment (including compatible source-vendor imports) is owned
# by this interface once it has been written.  Individual patches only provide
# statements; they never choose a destination marker or append to CIL directly.
POLICY_BEGIN_MARKER = ";; BEGIN common/selinux_merge managed policy"
POLICY_END_MARKER = ";; END common/selinux_merge managed policy"
# Keep the old names as in-module aliases for callers which only use the
# generic merge function.  They intentionally point at the new single block.
CIL_BEGIN_MARKER = POLICY_BEGIN_MARKER
CIL_END_MARKER = POLICY_END_MARKER
CONTEXT_BEGIN_MARKER = "# BEGIN common/selinux_merge imported mi_vendor entries"
CONTEXT_END_MARKER = "# END common/selinux_merge imported mi_vendor entries"
# The first implementation was exposed as a standalone patch.  Keep its
# managed block spelling recognizable while the unified caller migrates the
# already-generated tree in place; no old command/API is retained.
LEGACY_CIL_BEGIN_MARKER = ";; BEGIN common/merge_vendor_sepolicy imported mi_vendor rules"
LEGACY_CIL_END_MARKER = ";; END common/merge_vendor_sepolicy imported mi_vendor rules"
LEGACY_CONTEXT_BEGIN_MARKER = "# BEGIN common/merge_vendor_sepolicy imported mi_vendor entries"
LEGACY_CONTEXT_END_MARKER = "# END common/merge_vendor_sepolicy imported mi_vendor entries"
LEGACY_AVC_BEGIN_MARKER = ";; BEGIN common/fix_vendor_avc evidence-backed rules"
LEGACY_AVC_END_MARKER = ";; END common/fix_vendor_avc evidence-backed rules"
LEGACY_IMPORTED_CIL_BEGIN_MARKER = ";; BEGIN common/selinux_merge imported mi_vendor rules"
LEGACY_IMPORTED_CIL_END_MARKER = ";; END common/selinux_merge imported mi_vendor rules"

MANAGED_POLICY_MARKERS = (
    (POLICY_BEGIN_MARKER, POLICY_END_MARKER),
    (LEGACY_AVC_BEGIN_MARKER, LEGACY_AVC_END_MARKER),
    (LEGACY_CIL_BEGIN_MARKER, LEGACY_CIL_END_MARKER),
    (LEGACY_IMPORTED_CIL_BEGIN_MARKER, LEGACY_IMPORTED_CIL_END_MARKER),
)
SOURCE_POLICY_MARKERS = (
    (POLICY_BEGIN_MARKER, POLICY_END_MARKER),
    (LEGACY_CIL_BEGIN_MARKER, LEGACY_CIL_END_MARKER),
    (LEGACY_IMPORTED_CIL_BEGIN_MARKER, LEGACY_IMPORTED_CIL_END_MARKER),
)
CONTEXT_MARKERS = (
    (CONTEXT_BEGIN_MARKER, CONTEXT_END_MARKER),
    (LEGACY_CONTEXT_BEGIN_MARKER, LEGACY_CONTEXT_END_MARKER),
)
TEMPLATE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


_CIL_SCAN_RE = re.compile(r';[^\n]*|"(?:\\[\s\S]|[^"\\])*"?|[()]')
_CIL_TOKEN_RE = re.compile(r'"(?:\\[\s\S]|[^"\\])*"?|[()]|[^\s()]+')
_CIL_HEAD_RE = re.compile(r'^\(\s*([^\s()"]+)')


@dataclass(frozen=True)
class Statement:
    raw: str
    start: int
    end: int


@dataclass
class _TrackedStatement:
    raw: str
    start: int
    end: int
    is_base: bool
    managed_index: int | None = None


def normalize_cil(value: str) -> str:
    if (
        "  " not in value
        and "\n" not in value
        and "\t" not in value
        and "\r" not in value
        and "\f" not in value
        and "\v" not in value
    ):
        return value.strip()
    return " ".join(value.split())


def migrate_managed_markers(
    text: str,
    *,
    begin_marker: str,
    end_marker: str,
    legacy_begin_marker: str,
    legacy_end_marker: str,
) -> str:
    """Normalize the one managed import block without touching other comments."""

    lines = text.splitlines(keepends=True)
    current_begin = [
        index
        for index, line in enumerate(lines)
        if line.rstrip("\r\n") == begin_marker
    ]
    current_end = [
        index
        for index, line in enumerate(lines)
        if line.rstrip("\r\n") == end_marker
    ]
    legacy_begin = [
        index
        for index, line in enumerate(lines)
        if line.rstrip("\r\n") == legacy_begin_marker
    ]
    legacy_end = [
        index
        for index, line in enumerate(lines)
        if line.rstrip("\r\n") == legacy_end_marker
    ]
    if len(current_begin) > 1 or len(current_end) > 1:
        raise MergeError("SELinux 合并接口的当前边界标记重复")
    if len(legacy_begin) > 1 or len(legacy_end) > 1:
        raise MergeError("SELinux 合并接口的旧边界标记重复")
    if current_begin or current_end:
        if len(current_begin) != 1 or len(current_end) != 1:
            raise MergeError("SELinux 合并接口的当前边界标记不完整")
        if current_end[0] < current_begin[0]:
            raise MergeError("SELinux 合并接口的当前边界标记顺序错误")
    if legacy_begin or legacy_end:
        if len(legacy_begin) != 1 or len(legacy_end) != 1:
            raise MergeError("SELinux 合并接口的旧边界标记不完整")
        if legacy_end[0] < legacy_begin[0]:
            raise MergeError("SELinux 合并接口的旧边界标记顺序错误")
    if current_begin and legacy_begin:
        raise MergeError("SELinux 合并接口同时存在新旧边界标记")
    if legacy_begin:
        for index in legacy_begin:
            line_ending = "\n" if lines[index].endswith("\n") else ""
            lines[index] = begin_marker + line_ending
        for index in legacy_end:
            line_ending = "\n" if lines[index].endswith("\n") else ""
            lines[index] = end_marker + line_ending
    return "".join(lines)


def extract_managed_blocks(
    text: str,
    marker_pairs: tuple[tuple[str, str], ...] = MANAGED_POLICY_MARKERS,
) -> tuple[str, list[str]]:
    """Remove known managed blocks and return their bodies in file order.

    Older revisions wrote AVC rules and source-vendor imports under separate
    markers.  The unified interface must consume those blocks before adding a
    new one, otherwise rerunning a patch would leave duplicate policy.  Marker
    lines are comments, so extracting them does not alter unmanaged CIL.
    """

    lines = text.splitlines(keepends=True)
    spans: list[tuple[int, int, str]] = []
    for begin_marker, end_marker in marker_pairs:
        begin_indexes = [
            index
            for index, line in enumerate(lines)
            if line.rstrip("\r\n") == begin_marker
        ]
        end_indexes = [
            index
            for index, line in enumerate(lines)
            if line.rstrip("\r\n") == end_marker
        ]
        if len(begin_indexes) > 1 or len(end_indexes) > 1:
            raise MergeError(f"SELinux 托管策略边界标记重复：{begin_marker}")
        if bool(begin_indexes) != bool(end_indexes):
            raise MergeError(f"SELinux 托管策略边界标记不完整：{begin_marker}")
        if not begin_indexes:
            continue
        begin_index = begin_indexes[0]
        end_index = end_indexes[0]
        if end_index < begin_index:
            raise MergeError(f"SELinux 托管策略边界标记顺序错误：{begin_marker}")
        spans.append((begin_index, end_index, begin_marker))

    spans.sort()
    for previous, current in zip(spans, spans[1:]):
        if current[0] <= previous[1]:
            raise MergeError("SELinux 托管策略边界标记互相重叠")

    bodies = ["".join(lines[begin + 1 : end]) for begin, end, _ in spans]
    if not spans:
        return text, bodies
    covered = {index for begin, end, _ in spans for index in range(begin, end + 1)}
    cleaned = "".join(line for index, line in enumerate(lines) if index not in covered)
    return cleaned, bodies


def expand_fragment_template(fragment: str, api_version: str) -> str:
    """Expand the deliberately tiny fragment template language.

    Only ``${API_VERSION}`` is defined.  Rejecting every other placeholder is
    important: silently leaving a typo in a CIL fragment produces a policy
    which may compile differently on another API level.
    """

    if not re.fullmatch(r"[0-9]+", api_version):
        raise MergeError(f"API 版本无效：{api_version}")

    def replace(match: re.Match[str]) -> str:
        if match.group(1) != "API_VERSION":
            raise MergeError(f"SELinux 片段包含未支持的变量：{match.group(1)}")
        return api_version

    expanded = TEMPLATE_RE.sub(replace, fragment)
    if "${" in expanded:
        raise MergeError("SELinux 片段包含未解析的变量")
    return expanded


def split_cil_statements(policy: str) -> list[Statement]:
    """Return top-level CIL S-expressions without discarding target comments."""
    statements: list[Statement] = []
    start: int | None = None
    depth = 0

    for match in _CIL_SCAN_RE.finditer(policy):
        tok = match.group(0)
        c = tok[0]
        if c == ";":
            continue
        if c == '"':
            if len(tok) < 2 or tok[-1] != '"':
                raise MergeError("CIL 存在未闭合的字符串")
            continue
        if c == "(":
            if depth == 0:
                start = match.start()
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                raise MergeError("CIL 存在未匹配的右括号")
            if depth == 0:
                assert start is not None
                end = match.end()
                statements.append(Statement(policy[start:end], start, end))
                start = None

    if depth != 0 or start is not None:
        raise MergeError("CIL 存在未闭合的表达式")
    return statements


def tokenize_cil(statement: str) -> list[str]:
    tokens = _CIL_TOKEN_RE.findall(statement)
    for tok in tokens:
        if tok[0] == '"' and (len(tok) < 2 or tok[-1] != '"'):
            raise MergeError("CIL 字符串未闭合")
    return tokens


def cil_head(statement: Statement) -> str:
    raw = statement.raw
    match = _CIL_HEAD_RE.match(raw)
    if match is not None and '"' not in raw:
        return match.group(1)
    tokens = tokenize_cil(raw)
    if len(tokens) < 2 or tokens[0] != "(":
        raise MergeError("CIL 顶层表达式格式无效")
    return tokens[1]


def cil_key(statement: Statement) -> tuple[str, ...] | None:
    raw = statement.raw
    if raw and raw[0] == "(" and '"' not in raw:
        sp = raw.find(" ", 1)
        if sp > 1 and raw[1] not in " \t\n\r()":
            head = raw[1:sp]
            if "\t" not in head and "\n" not in head and "(" not in head and ")" not in head:
                if head != "genfscon" and head != "typeattributeset" and head not in NAMED_CIL_HEADS:
                    return None
                if (
                    head in NAMED_CIL_HEADS
                    and "\n" not in raw
                    and "\t" not in raw
                    and raw[-1] == ")"
                    and raw.count("(") == 1
                    and raw.count(")") == 1
                ):
                    parts = raw[1:-1].split()
                    if len(parts) >= 2:
                        return head, parts[1]
    match = _CIL_HEAD_RE.match(raw)
    if match is not None and '"' not in raw:
        head = match.group(1)
        if head != "genfscon" and head != "typeattributeset" and head not in NAMED_CIL_HEADS:
            return None
    tokens = tokenize_cil(raw)
    if len(tokens) < 2 or tokens[0] != "(":
        raise MergeError("CIL 顶层表达式格式无效")
    head = tokens[1]
    if head == "genfscon":
        if len(tokens) < 4:
            raise MergeError("genfscon 表达式缺少文件系统或路径")
        return head, tokens[2], tokens[3]
    if head == "typeattributeset":
        if len(tokens) < 4:
            raise MergeError("typeattributeset 表达式缺少属性名")
        return head, tokens[2]
    if head in NAMED_CIL_HEADS:
        if len(tokens) < 4:
            raise MergeError(f"{head} 表达式缺少名称")
        return head, tokens[2]
    return None


def simple_typeattributeset(statement: Statement) -> tuple[str, list[str]] | None:
    raw = statement.raw
    if "typeattributeset" not in raw:
        return None
    match = _CIL_HEAD_RE.match(raw)
    if match is None or match.group(1) != "typeattributeset":
        return None
    tokens = tokenize_cil(raw)
    if len(tokens) < 6 or tokens[:4] != ["(", "typeattributeset", tokens[2], "("]:
        return None
    if tokens[-2:] != [")", ")"] or any(token in {"(", ")"} for token in tokens[4:-2]):
        return None
    if any(token in {"and", "or", "xor", "not", "all"} for token in tokens[4:-2]):
        return None
    return tokens[2], tokens[4:-2]


def make_typeattributeset(attribute: str, members: list[str]) -> str:
    return f"(typeattributeset {attribute} ({' '.join(members)}))"


def build_key_map(
    statements: list[Statement],
    policy_label: str = "目标 CIL",
) -> dict[tuple[str, ...], list[Statement]]:
    result: dict[tuple[str, ...], list[Statement]] = {}
    for statement in statements:
        key = cil_key(statement)
        if key is None:
            continue
        previous = result.setdefault(key, [])
        if any(normalize_cil(item.raw) == normalize_cil(statement.raw) for item in previous):
            continue
        # Existing CIL assignments are additive, including boolean sets.
        # Cross-policy base_typeattr imports remain guarded by ABI validation
        # and the explicit conflict check in _merge_cil_statements.
        if previous and key[0] != "typeattributeset":
            raise MergeError(
                f"{policy_label} 内部存在冲突的策略键：{' '.join(key)}"
            )
        previous.append(statement)
    return result


def validate_base_typeattrs(target: list[Statement], source: list[Statement]) -> None:
    def collect(statements: list[Statement]) -> dict[str, str]:
        result: dict[str, str] = {}
        for statement in statements:
            key = cil_key(statement)
            if key is None or key[0] != "typeattributeset" or not BASE_TYPEATTR_RE.fullmatch(key[1]):
                continue
            value = normalize_cil(statement.raw)
            previous = result.setdefault(key[1], value)
            if previous != value:
                raise MergeError(f"同一策略中 base_typeattr 定义重复：{key[1]}")
        return result

    target_attrs = collect(target)
    source_attrs = collect(source)
    if target_attrs != source_attrs:
        missing_from_target = sorted(source_attrs.keys() - target_attrs.keys())
        missing_from_source = sorted(target_attrs.keys() - source_attrs.keys())
        different = sorted(
            name
            for name in target_attrs.keys() & source_attrs.keys()
            if target_attrs[name] != source_attrs[name]
        )
        details: list[str] = []
        if missing_from_target:
            details.append(f"底包缺少 {len(missing_from_target)} 项")
        if missing_from_source:
            details.append(f"原包缺少 {len(missing_from_source)} 项")
        if different:
            details.append(f"{len(different)} 项定义不同（例如 {different[0]}）")
        raise MergeError("base_typeattr ABI 不兼容：" + "；".join(details))


def _merge_cil_statements(
    target_policy: str,
    source_policy: str,
    *,
    validate_abi: bool,
    source_label: str,
) -> tuple[str, list[str], int, int]:
    """Merge one statement stream without creating a marker block.

    Keeping marker creation outside this primitive lets ``merge-policy`` feed
    several patch-owned fragments through the same conflict rules and emit one
    deterministic managed block at the end.
    """

    target = split_cil_statements(target_policy)
    source = split_cil_statements(source_policy)
    if validate_abi:
        validate_base_typeattrs(target, source)

    target_by_key = build_key_map(target)
    # Validate declarations while retaining legal additive assignments.
    build_key_map(source, source_label)
    target_normalized = {normalize_cil(statement.raw) for statement in target}
    original_statements = {id(statement) for statement in target}
    attribute_members: dict[str, list[str]] = {}
    for statement in target:
        simple = simple_typeattributeset(statement)
        if simple:
            members = attribute_members.setdefault(simple[0], [])
            members.extend(member for member in simple[1] if member not in members)
    replacements: dict[tuple[int, int], str] = {}
    additions: list[str] = []
    added = 0
    target_priority_conflicts = 0
    merged_attribute_sets = 0

    for source_statement in source:
        source_normalized = normalize_cil(source_statement.raw)
        if source_normalized in target_normalized:
            continue
        key = cil_key(source_statement)
        if key is None:
            additions.append(source_statement.raw.strip())
            target_normalized.add(source_normalized)
            added += 1
            continue
        target_statements = target_by_key.get(key)
        if target_statements is None:
            additions.append(source_statement.raw.strip())
            target_normalized.add(source_normalized)
            target_by_key[key] = [source_statement]
            simple = simple_typeattributeset(source_statement)
            if simple:
                attribute_members[simple[0]] = list(simple[1])
            added += 1
            continue
        if key[0] == "genfscon":
            # The final vendor policy owns path labels.  A source entry with
            # the same key is intentionally ignored, even if its value differs.
            target_priority_conflicts += 1
            continue
        if key[0] == "typeattributeset":
            attribute = key[1]
            if BASE_TYPEATTR_RE.fullmatch(attribute):
                raise MergeError(f"base_typeattr 通过 ABI 校验后仍未能去重：{attribute}")
            source_simple = simple_typeattributeset(source_statement)
            members = attribute_members.setdefault(attribute, [])
            missing = ([member for member in source_simple[1] if member not in members]
                       if source_simple else None)
            target_statement = target_statements[0]
            target_simple = simple_typeattributeset(target_statement)
            if (source_simple and target_simple and len(target_statements) == 1
                    and id(target_statement) in original_statements):
                members.extend(missing)
                replacement = make_typeattributeset(attribute, members)
                replacements[(target_statement.start, target_statement.end)] = replacement
                target_normalized.add(normalize_cil(replacement))
            elif missing is None or missing:
                # Preserve every existing expression verbatim. CIL unions
                # separate assignments; do not flatten NOT/AND/XOR expressions.
                addition = (make_typeattributeset(attribute, missing)
                            if source_simple else source_statement.raw.strip())
                additions.append(addition)
                target_normalized.add(normalize_cil(addition))
                target_statements.append(source_statement)
                if missing:
                    members.extend(missing)
                added += 1
            target_normalized.add(source_normalized)
            merged_attribute_sets += 1
            continue
        raise MergeError(f"同名 CIL 声明内容冲突：{' '.join(key)}")

    merged = target_policy
    for (start, end), replacement in sorted(replacements.items(), reverse=True):
        merged = merged[:start] + replacement + merged[end:]
    validate_genfscon_uniqueness(merged)
    return merged, additions, target_priority_conflicts, merged_attribute_sets


def _append_managed_block(
    policy: str,
    statements: list[str],
    marker_pairs: tuple[tuple[str, str], ...] = MANAGED_POLICY_MARKERS,
) -> str:
    """Append statements while retaining any current managed block content."""

    policy, existing_bodies = extract_managed_blocks(policy, marker_pairs)
    combined: list[str] = []
    seen: set[str] = set()
    for body in existing_bodies:
        for statement in split_cil_statements(body):
            normalized = normalize_cil(statement.raw)
            if normalized not in seen:
                combined.append(statement.raw.strip())
                seen.add(normalized)
    for statement in statements:
        normalized = normalize_cil(statement)
        if normalized not in seen:
            combined.append(statement.strip())
            seen.add(normalized)
    if not combined:
        return policy
    policy = policy.rstrip("\n")
    return (
        f"{policy}\n\n{POLICY_BEGIN_MARKER}\n"
        + "\n".join(combined)
        + f"\n{POLICY_END_MARKER}\n"
    )


def merge_cil(target_policy: str, source_policy: str) -> tuple[str, int, int, int]:
    """Merge a compatible source vendor CIL and emit the unified marker block."""

    # Source imports may be rerun after an older standalone patch.  Consume
    # every known managed policy block before merging the fresh source stream.
    target_policy, old_bodies = extract_managed_blocks(
        target_policy, SOURCE_POLICY_MARKERS
    )
    preserved_additions: list[str] = []
    for body in old_bodies:
        target_policy, body_additions, _, _ = _merge_cil_statements(
            target_policy,
            body,
            validate_abi=False,
            source_label="已生成托管 CIL",
        )
        preserved_additions.extend(body_additions)
    if preserved_additions:
        target_policy = _append_managed_block(
            target_policy,
            preserved_additions,
            SOURCE_POLICY_MARKERS,
        )
    merged, additions, conflicts, attributes = _merge_cil_statements(
        target_policy,
        source_policy,
        validate_abi=True,
        source_label="原包 CIL",
    )
    newly_added = len(additions)
    if additions:
        merged = _append_managed_block(merged, additions, SOURCE_POLICY_MARKERS)
    merged, managed_bodies = extract_managed_blocks(merged, SOURCE_POLICY_MARKERS)
    additions = [line for body in managed_bodies for line in split_cil_statements(body)]
    # ``managed_bodies`` contains raw CIL expressions, not strings.  Normalize
    # them only at the final append so reruns retain deterministic formatting.
    additions = [statement.raw.strip() for statement in additions]
    if additions:
        merged = _append_managed_block(merged, additions, SOURCE_POLICY_MARKERS)
    return merged, newly_added, conflicts, attributes


def merge_policy_fragments(
    policy: str,
    fragments: list[str],
    api_version: str,
    replace_markers: tuple[tuple[str, str], ...] = (),
) -> tuple[str, int, int, int]:
    """Merge patch-owned CIL fragments through one managed policy block.

    ``fragments`` are intentionally opaque to this module: no AVC, display or
    vendor-specific rule is embedded here.  Existing blocks from both the old
    standalone patches and this interface are migrated and deduplicated.
    """

    # A provider can explicitly supersede a legacy block when its rule
    # generator has changed (for example the AVC patch's unsafe early
    # revision).  Marker names are metadata, not policy rules; the generic
    # interface still remains unaware of the statements themselves.
    for marker_pair in replace_markers:
        policy, _ = extract_managed_blocks(policy, (marker_pair,))
    target, old_bodies = extract_managed_blocks(policy)
    candidate_bodies: list[str] = list(old_bodies)
    for fragment in fragments:
        expanded = expand_fragment_template(fragment, api_version)
        fragment_without_markers, fragment_bodies = extract_managed_blocks(expanded)
        candidate_bodies.extend(fragment_bodies)
        # A normal fragment has no marker; a mixed fragment may contain both
        # comments/markers and additional unmarked expressions, so retain the
        # residual stream as well.
        if fragment_without_markers.strip():
            candidate_bodies.append(fragment_without_markers)

    # Parse the target CIL ONCE and fold all fragments into in-memory structures,
    # preserving exact per-fragment conflict, deduplication, and in-place replacement
    # semantics without O(F * N) reparsing of the full vendor policy.
    base_statements = split_cil_statements(target)
    target_by_key: dict[tuple[str, ...], list[_TrackedStatement]] = {}
    tracked_base: list[_TrackedStatement] = []
    target_normalized_counts: dict[str, int] = {}
    attribute_members: dict[str, list[str]] = {}
    genfscon_seen: dict[tuple[str, ...], str] = {}

    for stmt in base_statements:
        tracked = _TrackedStatement(stmt.raw, stmt.start, stmt.end, is_base=True)
        tracked_base.append(tracked)
        norm = normalize_cil(stmt.raw)
        target_normalized_counts[norm] = target_normalized_counts.get(norm, 0) + 1
        key = cil_key(stmt)
        if key is not None:
            previous = target_by_key.setdefault(key, [])
            if not any(normalize_cil(item.raw) == norm for item in previous):
                if previous and key[0] != "typeattributeset":
                    raise MergeError(f"目标 CIL 内部存在冲突的策略键：{' '.join(key)}")
                previous.append(tracked)
            if key[0] == "genfscon":
                prev_gen = genfscon_seen.setdefault(key, norm)
                if prev_gen != norm:
                    raise MergeError(f"合并结果存在冲突的 genfscon：{' '.join(key)}")
        simple = simple_typeattributeset(stmt)
        if simple:
            members = attribute_members.setdefault(simple[0], [])
            members.extend(member for member in simple[1] if member not in members)

    base_replacements: dict[tuple[int, int], str] = {}
    managed_statements: list[str] = []
    managed_seen_norm: set[str] = set()
    committed_ids: set[int] = {id(item) for item in tracked_base}

    added = 0
    legacy_added = 0
    conflicts = 0
    attributes = 0
    for index, body in enumerate(candidate_bodies):
        source = split_cil_statements(body)
        build_key_map(source, f"SELinux 片段 {index + 1}")

        original_statements = set(committed_ids)
        fragment_normalized = {
            norm for norm, count in target_normalized_counts.items() if count > 0
        }
        body_additions: list[tuple[str, _TrackedStatement | None]] = []
        body_conflicts = 0
        body_attributes = 0

        for source_statement in source:
            source_normalized = normalize_cil(source_statement.raw)
            if source_normalized in fragment_normalized:
                continue
            key = cil_key(source_statement)
            if key is None:
                raw_stripped = source_statement.raw.strip()
                body_additions.append((raw_stripped, None))
                fragment_normalized.add(source_normalized)
                continue
            target_statements = target_by_key.get(key)
            if target_statements is None:
                raw_stripped = source_statement.raw.strip()
                tracked = _TrackedStatement(raw_stripped, 0, 0, is_base=False)
                body_additions.append((raw_stripped, tracked))
                fragment_normalized.add(source_normalized)
                target_by_key[key] = [tracked]
                if key[0] == "genfscon":
                    prev_gen = genfscon_seen.setdefault(key, source_normalized)
                    if prev_gen != source_normalized:
                        raise MergeError(f"合并结果存在冲突的 genfscon：{' '.join(key)}")
                simple = simple_typeattributeset(source_statement)
                if simple:
                    attribute_members[simple[0]] = list(simple[1])
                continue
            if key[0] == "genfscon":
                body_conflicts += 1
                continue
            if key[0] == "typeattributeset":
                attribute = key[1]
                if BASE_TYPEATTR_RE.fullmatch(attribute):
                    raise MergeError(f"base_typeattr 通过 ABI 校验后仍未能去重：{attribute}")
                source_simple = simple_typeattributeset(source_statement)
                members = attribute_members.setdefault(attribute, [])
                missing = (
                    [member for member in source_simple[1] if member not in members]
                    if source_simple
                    else None
                )
                target_statement = target_statements[0]
                target_simple = simple_typeattributeset(
                    Statement(target_statement.raw, 0, len(target_statement.raw))
                )
                if (
                    source_simple
                    and target_simple
                    and len(target_statements) == 1
                    and id(target_statement) in original_statements
                ):
                    old_norm = normalize_cil(target_statement.raw)
                    members.extend(missing)
                    replacement = make_typeattributeset(attribute, members)
                    new_norm = normalize_cil(replacement)
                    if target_statement.is_base:
                        base_replacements[(target_statement.start, target_statement.end)] = replacement
                    else:
                        assert target_statement.managed_index is not None
                        managed_statements[target_statement.managed_index] = replacement
                        managed_seen_norm.discard(old_norm)
                        managed_seen_norm.add(new_norm)
                    target_statement.raw = replacement
                    target_normalized_counts[old_norm] = target_normalized_counts.get(old_norm, 1) - 1
                    target_normalized_counts[new_norm] = target_normalized_counts.get(new_norm, 0) + 1
                    fragment_normalized.add(new_norm)
                elif missing is None or missing:
                    addition = (
                        make_typeattributeset(attribute, missing)
                        if source_simple
                        else source_statement.raw.strip()
                    )
                    add_norm = normalize_cil(addition)
                    tracked = _TrackedStatement(addition, 0, 0, is_base=False)
                    body_additions.append((addition, tracked))
                    fragment_normalized.add(add_norm)
                    target_statements.append(tracked)
                    if missing:
                        members.extend(missing)
                fragment_normalized.add(source_normalized)
                body_attributes += 1
                continue
            raise MergeError(f"同名 CIL 声明内容冲突：{' '.join(key)}")

        if body_additions:
            for stmt_text, tracked in body_additions:
                norm = normalize_cil(stmt_text)
                if norm not in managed_seen_norm:
                    pos = len(managed_statements)
                    managed_statements.append(stmt_text)
                    managed_seen_norm.add(norm)
                    target_normalized_counts[norm] = target_normalized_counts.get(norm, 0) + 1
                    if tracked is not None:
                        tracked.managed_index = pos
                        committed_ids.add(id(tracked))
                elif tracked is not None:
                    committed_ids.add(id(tracked))
            if index < len(old_bodies):
                legacy_added += len(body_additions)
        added += len(body_additions)
        conflicts += body_conflicts
        attributes += body_attributes

    if base_replacements:
        chunks: list[str] = []
        cursor = 0
        for (start, end), replacement in sorted(base_replacements.items()):
            chunks.append(target[cursor:start])
            chunks.append(replacement)
            cursor = end
        chunks.append(target[cursor:])
        target = "".join(chunks)

    final_managed: list[str] = []
    final_seen: set[str] = set()
    for stmt_text in managed_statements:
        norm = normalize_cil(stmt_text)
        if norm not in final_seen:
            final_managed.append(stmt_text.strip())
            final_seen.add(norm)
    if final_managed:
        target = target.rstrip("\n")
        target = (
            f"{target}\n\n{POLICY_BEGIN_MARKER}\n"
            + "\n".join(final_managed)
            + f"\n{POLICY_END_MARKER}\n"
        )
    return target, max(0, added - legacy_added), conflicts, attributes


def validate_genfscon_uniqueness(policy: str) -> None:
    seen: dict[tuple[str, ...], str] = {}
    for statement in split_cil_statements(policy):
        key = cil_key(statement)
        if key is None or key[0] != "genfscon":
            continue
        normalized = normalize_cil(statement.raw)
        previous = seen.setdefault(key, normalized)
        if previous != normalized:
            raise MergeError(f"合并结果存在冲突的 genfscon：{' '.join(key)}")


def context_key(filename: str, line: str) -> str:
    fields = line.split()
    if filename == "vendor_seapp_contexts":
        # domain/type/level* are outputs; the remaining fields select the app.
        # Treat two entries with the same selectors as one key so the bottom
        # package keeps priority instead of importing a competing assignment.
        output_fields = {"domain", "type", "level", "levelFrom"}
        selectors: list[str] = []
        for field in fields:
            if "=" not in field:
                raise MergeError(
                    f"{filename} 存在格式无效的 context 条目：{line}"
                )
            name, _ = field.split("=", 1)
            if name not in output_fields:
                selectors.append(field.replace("\\", ""))
        if not selectors:
            raise MergeError(f"{filename} 条目缺少应用选择器：{line}")
        return " ".join(selectors)
    if len(fields) < 2:
        raise MergeError(f"{filename} 存在格式无效的 context 条目：{line}")
    if filename.endswith("_property_contexts"):
        # Android property_info keeps exact and prefix selectors separately.
        # A missing match mode is the legacy prefix spelling.
        mode=fields[2] if len(fields)>2 else "prefix"
        if mode not in ("exact","prefix"):
            raise MergeError(f"{filename} 不支持的属性匹配方式：{line}")
        return fields[0]+" "+mode
    # Context compilers accept both escaped and unescaped punctuation.  Treat
    # those spellings as one path for conflict/deduplication, while retaining
    # the original selected line when writing it back.
    return fields[0].replace("\\", "")


def context_value(filename: str, line: str) -> tuple[str, ...]:
    """Compare assignments separately from their canonical selectors."""
    fields = line.split()
    if filename == "vendor_seapp_contexts":
        # Keep the existing seapp field-order and selector semantics.
        return tuple(fields)
    if filename.endswith("_property_contexts"):
        # The key already includes exact/prefix (including implicit prefix).
        return (fields[1], *fields[3:])
    return tuple(fields[1:])


def context_policy_types(line: str) -> set[str]:
    return set(
        re.findall(
            r"(?:u:object_r:|(?:domain|type)=)([A-Za-z0-9_]+)(?::s0)?",
            line,
        )
    )


def policy_types(policy: str) -> set[str]:
    return {
        key[1]
        for statement in split_cil_statements(policy)
        if (key := cil_key(statement)) is not None and key[0] == "type"
    }


def merge_contexts(
    target: str,
    source: str,
    filename: str,
    allowed_types: set[str] | None = None,
) -> tuple[str, int, int, int]:
    target, managed_bodies = extract_managed_blocks(target, CONTEXT_MARKERS)
    target_lines: list[str] = []
    seen: dict[str, tuple[str, ...]] = {}
    managed_entries: list[str] = []
    for raw in target.splitlines(keepends=True):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            target_lines.append(raw)
            continue
        key = context_key(filename, stripped)
        value = context_value(filename, stripped)
        previous = seen.get(key)
        if previous is not None:
            if previous != value:
                raise MergeError(f"目标 {filename} 存在冲突条目：{key}")
            continue
        seen[key] = value
        target_lines.append(raw)
    target = "".join(target_lines)
    for body in managed_bodies:
        for raw in body.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                managed_entries.append(raw)
                continue
            key = context_key(filename, stripped)
            value = context_value(filename, stripped)
            previous = seen.get(key)
            if previous is not None:
                if previous != value:
                    raise MergeError(f"目标 {filename} 存在冲突条目：{key}")
                continue
            seen[key] = value
            managed_entries.append(stripped)

    additions: list[str] = []
    added = 0
    conflicts = 0
    unavailable_types = 0
    for raw in source.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = context_key(filename, stripped)
        value = context_value(filename, stripped)
        entry_types = context_policy_types(stripped)
        if allowed_types is not None and not entry_types.issubset(allowed_types):
            unavailable_types += 1
            continue
        previous = seen.get(key)
        if previous is None:
            # Keep the source spelling (including escaped punctuation) for a
            # newly selected entry; only the comparison key is normalized.
            additions.append(stripped)
            seen[key] = value
            added += 1
        elif previous != value:
            conflicts += 1

    merged_entries = [*managed_entries, *additions]
    merged = target
    if merged_entries:
        merged = merged.rstrip("\n")
        merged += (
            f"\n\n{CONTEXT_BEGIN_MARKER}\n"
            + "\n".join(merged_entries)
            + f"\n{CONTEXT_END_MARKER}\n"
        )
    return merged, added, conflicts, unavailable_types


def normalize_managed_contexts(target: str, filename: str) -> str:
    """Place imported managed entries after every unmanaged context entry."""

    normalized, _, _, _ = merge_contexts(target, "", filename)
    return normalized


def ensure_regular_file(path: Path, label: str) -> None:
    if not path.is_file() or path.is_symlink():
        raise MergeError(f"{label} 不存在或不是普通文件：{path}")


def read_version_marker(path: Path, label: str) -> str:
    ensure_regular_file(path, label)
    value = path.read_text(encoding="utf-8").strip()
    if not value or "\n" in value or "\r" in value:
        raise MergeError(f"{label} 不是单一有效版本标记：{path}")
    return value


def write_output_file(path: Path, content: str, label: str) -> None:
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file():
            raise MergeError(f"{label} 不是可安全覆盖的普通文件：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def merge_directories(target_dir: Path, source_dir: Path, output_dir: Path, contexts_only: bool = False) -> None:
    if not target_dir.is_dir() or target_dir.is_symlink():
        raise MergeError(f"底包 SELinux 目录无效：{target_dir}")
    if not source_dir.is_dir() or source_dir.is_symlink():
        raise MergeError(f"原包 SELinux 目录无效：{source_dir}")
    if output_dir.exists():
        if not output_dir.is_dir() or output_dir.is_symlink():
            raise MergeError(f"输出目录无效：{output_dir}")
    else:
        output_dir.mkdir(parents=True)

    target_policy = target_dir / "vendor_sepolicy.cil"
    source_policy = source_dir / "vendor_sepolicy.cil"
    ensure_regular_file(target_policy, "底包 vendor policy")
    ensure_regular_file(source_policy, "原包 vendor policy")
    for version_filename in (() if contexts_only else VERSION_FILES):
        target_version = read_version_marker(
            target_dir / version_filename,
            f"底包 {version_filename}",
        )
        source_version = read_version_marker(
            source_dir / version_filename,
            f"原包 {version_filename}",
        )
        if target_version != source_version:
            raise MergeError(
                f"SELinux 版本标记不一致，拒绝跨 ABI 合并：{version_filename} "
                f"（底包 {target_version}，原包 {source_version}）"
            )
    target_policy_text = target_policy.read_text(encoding="utf-8")
    source_policy_text = source_policy.read_text(encoding="utf-8")
    # In the incompatible-ABI fallback, only types native to the bottom policy
    # may make source contexts importable.  Types added by patch-owned managed
    # fragments carry their own explicit contexts; counting them here would
    # expand the imported source set only on the second run and break
    # idempotence.
    unmanaged_target_policy, _ = extract_managed_blocks(target_policy_text)
    target_types = policy_types(unmanaged_target_policy)
    cil_compatible = not contexts_only
    try:
        if contexts_only:
            raise MergeError("显式跨版本 contexts-only：保留目标 ABI，不导入来源 CIL")
        validate_base_typeattrs(
            split_cil_statements(target_policy_text),
            split_cil_statements(source_policy_text),
        )
    except MergeError as error:
        cil_compatible = False
        print(f"WARN vendor_sepolicy.cil: {error}；保留底包 CIL，仅合并现有类型可承载的 contexts")

    if cil_compatible:
        merged_policy, added, cil_conflicts, attributes = merge_cil(
            target_policy_text,
            source_policy_text,
        )
        write_output_file(
            output_dir / target_policy.name,
            merged_policy,
            "vendor SELinux 合并输出",
        )
        print(
            "vendor_sepolicy.cil: "
            f"新增 {added} 条，底包优先跳过 {cil_conflicts} 条 genfscon 冲突，"
            f"合并 {attributes} 个 typeattributeset"
        )

    for filename in CONTEXT_FILES:
        target = target_dir / filename
        source = source_dir / filename
        if not target.exists() or not source.exists():
            print(f"{filename}: 缺少一侧文件，跳过")
            continue
        ensure_regular_file(target, f"底包 {filename}")
        ensure_regular_file(source, f"原包 {filename}")
        merged, context_added, conflicts, unavailable_types = merge_contexts(
            target.read_text(encoding="utf-8"),
            source.read_text(encoding="utf-8"),
            filename,
            None if cil_compatible else target_types,
        )
        write_output_file(
            output_dir / filename,
            merged,
            "vendor SELinux contexts 合并输出",
        )
        print(
            f"{filename}: 新增 {context_added} 条，底包优先跳过 {conflicts} 条冲突，"
            f"跳过 {unavailable_types} 条目标 policy 不含类型的来源条目"
        )


PROPERTY_CONTEXT_TARGETS = frozenset(
    {"vendor_property_contexts", "precompiled_property_contexts"}
)


def _load_metadata_module(tool_path: Path):
    ensure_regular_file(tool_path, "分区元数据工具")
    spec = importlib.util.spec_from_file_location("selinux_partition_metadata", tool_path)
    if spec is None or spec.loader is None:
        raise MergeError(f"无法加载分区元数据工具：{tool_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _parse_property_context_fragment(fragment_text: str) -> dict[str, str]:
    overrides: dict[str, str] = {}
    for raw in fragment_text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = context_key("vendor_property_contexts", stripped)
        fields = stripped.split()
        if not re.fullmatch(r"u:object_r:[A-Za-z0-9_]+:s0", fields[1]):
            raise MergeError(f"property_contexts bundle 标签无效：{stripped}")
        if key in overrides:
            raise MergeError(f"property_contexts bundle 选择器重复：{key}")
        overrides[key] = " ".join(fields)
    if not overrides:
        raise MergeError("property_contexts bundle 没有有效条目")
    return overrides


def _parse_non_property_context_fragment(
    fragment_text: str, fragment_path: Path
) -> list[tuple[str, str, str, str]]:
    entries: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for raw in fragment_text.splitlines():
        line = raw.rstrip("\r")
        stripped = line.strip(" \t")
        if not stripped or stripped.startswith("#"):
            continue
        fields = re.split(r"[ \t]+", stripped)
        if len(fields) != 2:
            raise MergeError(f"SELinux context 片段格式错误：{fragment_path}")
        c_key, c_val = fields
        match = re.fullmatch(r"u:object_r:([A-Za-z0-9_]+):s0", c_val)
        if not match:
            raise MergeError(f"SELinux context 片段格式错误：{fragment_path}")
        norm_key = c_key.replace("\\", "")
        if norm_key in seen:
            raise MergeError(f"SELinux context 片段键重复：{c_key}（{fragment_path}）")
        seen.add(norm_key)
        entries.append((c_key, norm_key, c_val, match.group(1)))
    if not entries:
        raise MergeError(f"SELinux context 片段没有有效条目：{fragment_path}")
    return entries


def _merge_property_contexts_bundle(target: str, overrides: dict[str, str]) -> str:
    filename = "vendor_property_contexts"
    normalized, _, _, _ = merge_contexts(target, "", filename)
    lines: list[str] = []
    remaining = dict(overrides)
    for raw in normalized.splitlines(keepends=True):
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            key = context_key(filename, stripped)
            if key in overrides:
                raw = overrides[key] + "\n"
                remaining.pop(key, None)
        lines.append(raw)
    merged, _, _, _ = merge_contexts(
        "".join(lines), "\n".join(remaining.values()), filename
    )
    return merged


def _verify_property_contexts_bundle(target: str, overrides: dict[str, str]) -> None:
    filename = "vendor_property_contexts"
    occurrences: dict[str, list[tuple[str, ...]]] = {key: [] for key in overrides}
    for raw in target.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key = context_key(filename, stripped)
        if key in occurrences:
            occurrences[key].append(context_value(filename, stripped))
    for key, entry in overrides.items():
        expected_val = context_value(filename, entry)
        if occurrences[key] != [expected_val]:
            raise MergeError(f"SELinux property context 未唯一应用或标签/类型不一致：{key}")


def _index_non_property_lines(
    target_lines: list[str],
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    key_counts: dict[str, int] = {}
    exact_counts: dict[tuple[str, str], int] = {}
    for raw in target_lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        actual_key = fields[0].replace("\\", "")
        key_counts[actual_key] = key_counts.get(actual_key, 0) + 1
        if len(fields) == 2:
            pair = (actual_key, fields[1])
            exact_counts[pair] = exact_counts.get(pair, 0) + 1
    return key_counts, exact_counts


def _verify_non_property_contexts(
    index: tuple[dict[str, int], dict[tuple[str, str], int]],
    entries: list[tuple[str, str, str, str]],
    target_path: Path,
) -> None:
    key_counts, exact_counts = index
    for raw_key, norm_key, expected_val, _ in entries:
        if key_counts.get(norm_key, 0) != 1 or exact_counts.get((norm_key, expected_val), 0) != 1:
            raise MergeError(f"SELinux context 未唯一应用或标签不一致：{raw_key}（{target_path}）")


def _write_preserve_mode(path: Path, content: str) -> None:
    current = path.read_text(encoding="utf-8", errors="surrogateescape")
    if current == content:
        return
    target_stat = path.stat()
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.ctx.", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(
            descriptor, "w", encoding="utf-8", errors="surrogateescape", newline="\n"
        ) as stream:
            stream.write(content)
        os.chmod(temporary_path, stat.S_IMODE(target_stat.st_mode))
        if hasattr(os, "chown"):
            try:
                os.chown(temporary_path, target_stat.st_uid, target_stat.st_gid)
            except PermissionError:
                pass
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _read_context_manifest(manifest_path: Path) -> list[tuple[str, str, Path]]:
    ensure_regular_file(manifest_path, "SELinux context bundle 清单")
    rows: list[tuple[str, str, Path]] = []
    for raw in manifest_path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != 3 or not all(fields):
            raise MergeError(f"SELinux context bundle 清单格式错误：{manifest_path}")
        owner, target_name, fragment_str = fields
        fragment_path = Path(fragment_str)
        ensure_regular_file(fragment_path, "SELinux context 片段")
        rows.append((owner, target_name, fragment_path))
    return rows


def batch_context_bundles(
    *,
    mode: str,
    manifest_path: Path,
    target_map: dict[str, Path],
    core_policies: list[Path],
    extra_property_policies: list[Path],
    metadata_tool_path: Path | None,
    normalizations: list[tuple[str, str]],
    remove_prefixes: list[tuple[str, Path, str]],
) -> None:
    rows = _read_context_manifest(manifest_path)

    if mode == "check-ownership":
        owners: dict[tuple[str, str], tuple[str, Path]] = {}
        for owner, target_name, fragment_path in rows:
            fragment_text = fragment_path.read_text(encoding="utf-8")
            if target_name in PROPERTY_CONTEXT_TARGETS:
                keys = list(_parse_property_context_fragment(fragment_text).keys())
            else:
                keys = []
                for raw in fragment_text.splitlines():
                    stripped = raw.rstrip("\r").strip(" \t")
                    if not stripped or stripped.startswith("#"):
                        continue
                    c_key = re.split(r"[ \t]+", stripped, maxsplit=1)[0]
                    keys.append(c_key.replace("\\", ""))
            for norm_key in keys:
                ownership_key = (target_name, norm_key)
                prev = owners.get(ownership_key)
                if prev is not None:
                    raise MergeError(
                        f"SELinux bundle contexts 键冲突：{target_name}:{norm_key}\n"
                        f"已由 {prev[0]} 提供：{prev[1]}\n"
                        f"又由 {owner} 提供：{fragment_path}"
                    )
                owners[ownership_key] = (owner, fragment_path)
        return

    parsed_rows: list[tuple[str, str, Path, str, object]] = []
    for owner, target_name, fragment_path in rows:
        if target_name not in target_map:
            raise MergeError(f"不受支持的 SELinux bundle contexts 目标：{target_name}")
        fragment_text = fragment_path.read_text(encoding="utf-8")
        if target_name in PROPERTY_CONTEXT_TARGETS:
            parsed = _parse_property_context_fragment(fragment_text)
        else:
            parsed = _parse_non_property_context_fragment(fragment_text, fragment_path)
        parsed_rows.append((owner, target_name, fragment_path, fragment_text, parsed))

    if mode == "verify-only":
        prop_buffers: dict[str, str] = {}
        nonprop_indexes: dict[str, tuple[dict[str, int], dict[tuple[str, str], int]]] = {}
        for target_name, target_path in target_map.items():
            ensure_regular_file(target_path, f"SELinux context 目标 {target_name}")
            if target_name in PROPERTY_CONTEXT_TARGETS:
                prop_buffers[target_name] = target_path.read_text(encoding="utf-8")
            else:
                lines = [
                    line.rstrip("\r\n")
                    for line in target_path.read_text(
                        encoding="utf-8", errors="surrogateescape"
                    ).splitlines()
                ]
                nonprop_indexes[target_name] = _index_non_property_lines(lines)
        for _owner, target_name, _fragment_path, _fragment_text, parsed in parsed_rows:
            if target_name in PROPERTY_CONTEXT_TARGETS:
                _verify_property_contexts_bundle(prop_buffers[target_name], parsed)
            else:
                _verify_non_property_contexts(
                    nonprop_indexes[target_name], parsed, target_map[target_name]
                )
        return

    if mode != "apply":
        raise MergeError(f"未知 batch-context-bundles 模式：{mode}")
    if metadata_tool_path is None:
        raise MergeError("batch-context-bundles apply 需要 --metadata-tool")
    metadata_tool = _load_metadata_module(metadata_tool_path)

    # Parse policy files ONCE to collect declared types.
    core_exact_types: set[str] = set()
    all_cil_types: set[str] = set()
    cil_type_re = re.compile(r"\(type\s+([A-Za-z0-9_]+)\)")
    for policy_path in core_policies:
        ensure_regular_file(policy_path, "SELinux policy 输入")
        policy_text = policy_path.read_text(encoding="utf-8")
        for line in policy_text.splitlines():
            if line.startswith("(type ") and line.endswith(")"):
                core_exact_types.add(line[6:-1])
        all_cil_types.update(cil_type_re.findall(policy_text))
    for policy_path in extra_property_policies:
        ensure_regular_file(policy_path, "property_contexts policy 输入")
        all_cil_types.update(cil_type_re.findall(policy_path.read_text(encoding="utf-8")))

    # Load all target files into memory ONCE.
    prop_buffers = {}
    nonprop_buffers: dict[str, list[str]] = {}
    nonprop_raw_text: dict[str, str] = {}
    path_to_nonprop_target: dict[Path, str] = {}
    for target_name, target_path in target_map.items():
        ensure_regular_file(target_path, f"SELinux context 目标 {target_name}")
        if target_name in PROPERTY_CONTEXT_TARGETS:
            prop_buffers[target_name] = target_path.read_text(encoding="utf-8")
        else:
            lines = metadata_tool.read_lines(target_path)
            nonprop_buffers[target_name] = lines
            path_to_nonprop_target[target_path.resolve()] = target_name

    # Validate, merge, verify applied, and verify idempotency for every fragment in order.
    for _owner, target_name, fragment_path, _fragment_text, parsed in parsed_rows:
        target_path = target_map[target_name]
        if target_name in PROPERTY_CONTEXT_TARGETS:
            overrides = parsed
            for entry in overrides.values():
                prop_type = entry.split()[1].split(":")[2]
                if prop_type not in all_cil_types:
                    raise MergeError(
                        f"生成的 policy 缺少 property_contexts bundle 类型：{prop_type}"
                    )
            merged = _merge_property_contexts_bundle(prop_buffers[target_name], overrides)
            _verify_property_contexts_bundle(merged, overrides)
            if _merge_property_contexts_bundle(merged, overrides) != merged:
                raise MergeError(
                    f"SELinux context 合并不是幂等结果：{fragment_path} -> {target_path}"
                )
            prop_buffers[target_name] = merged
        else:
            entries = parsed
            for _raw_key, _norm_key, _c_val, c_type in entries:
                if c_type not in core_exact_types:
                    raise MergeError(f"生成的 vendor policy 缺少 context 类型：{c_type}")
            patch_lines = metadata_tool.read_lines(fragment_path)
            merged_lines = metadata_tool.normalize_lines_for_write(
                target_path,
                metadata_tool.merge_metadata(
                    patch_lines, nonprop_buffers[target_name], "contexts"
                ),
                "contexts",
            )
            _verify_non_property_contexts(
                _index_non_property_lines(merged_lines), entries, target_path
            )
            repeat_lines = metadata_tool.normalize_lines_for_write(
                target_path,
                metadata_tool.merge_metadata(patch_lines, merged_lines, "contexts"),
                "contexts",
            )
            if repeat_lines != merged_lines:
                raise MergeError(
                    f"SELinux context 合并不是幂等结果：{fragment_path} -> {target_path}"
                )
            nonprop_buffers[target_name] = merged_lines

    # Normalize requested managed context targets in memory.
    for target_name, logical_filename in normalizations:
        if target_name not in target_map:
            raise MergeError(f"不受支持的规范化 contexts 目标：{target_name}")
        if target_name in PROPERTY_CONTEXT_TARGETS:
            prop_buffers[target_name] = normalize_managed_contexts(
                prop_buffers[target_name], logical_filename
            )
        else:
            lines = nonprop_buffers[target_name]
            rendered = "\n".join(lines) + ("\n" if lines else "")
            normalized_text = normalize_managed_contexts(rendered, logical_filename)
            nonprop_raw_text[target_name] = normalized_text
            nonprop_buffers[target_name] = normalized_text.splitlines()

    # Post-normalization verification and idempotency check across all fragments.
    cached_nonprop_indexes: dict[str, tuple[dict[str, int], dict[tuple[str, str], int]]] = {}
    for _owner, target_name, fragment_path, _fragment_text, parsed in parsed_rows:
        target_path = target_map[target_name]
        if target_name in PROPERTY_CONTEXT_TARGETS:
            overrides = parsed
            current_text = prop_buffers[target_name]
            _verify_property_contexts_bundle(current_text, overrides)
            if _merge_property_contexts_bundle(current_text, overrides) != current_text:
                raise MergeError(
                    f"SELinux context 合并不是幂等结果：{fragment_path} -> {target_path}"
                )
        else:
            entries = parsed
            current_lines = nonprop_buffers[target_name]
            index = cached_nonprop_indexes.get(target_name)
            if index is None:
                index = _index_non_property_lines(current_lines)
                cached_nonprop_indexes[target_name] = index
            _verify_non_property_contexts(index, entries, target_path)
            patch_lines = metadata_tool.read_lines(fragment_path)
            repeat_lines = metadata_tool.normalize_lines_for_write(
                target_path,
                metadata_tool.merge_metadata(patch_lines, current_lines, "contexts"),
                "contexts",
            )
            current_rendered = nonprop_raw_text.get(
                target_name,
                "\n".join(current_lines) + ("\n" if current_lines else ""),
            )
            repeat_rendered = "\n".join(repeat_lines) + ("\n" if repeat_lines else "")
            if repeat_rendered != current_rendered:
                raise MergeError(
                    f"SELinux context 合并不是幂等结果：{fragment_path} -> {target_path}"
                )

    # Apply requested metadata prefix removals (e.g. stale precompiled_sepolicy entries).
    external_prefix_batches: dict[tuple[str, Path], list[str]] = {}
    for kind, target_path, prefix in remove_prefixes:
        metadata_tool.validate_prefix(kind, prefix)
        resolved = target_path.resolve()
        if kind == "contexts" and resolved in path_to_nonprop_target:
            t_name = path_to_nonprop_target[resolved]
            nonprop_buffers[t_name] = metadata_tool.remove_prefix(
                nonprop_buffers[t_name], "contexts", prefix
            )
            nonprop_raw_text.pop(t_name, None)
        else:
            external_prefix_batches.setdefault((kind, target_path), []).append(prefix)

    # Commit all modified buffers atomically, preserving file modes.
    for target_name, text in prop_buffers.items():
        _write_preserve_mode(target_map[target_name], text)
    for target_name, lines in nonprop_buffers.items():
        target_path = target_map[target_name]
        if target_name in nonprop_raw_text:
            _write_preserve_mode(target_path, nonprop_raw_text[target_name])
        else:
            metadata_tool.write_lines(
                target_path, lines, "contexts", preserve_from=target_path
            )
    for (kind, target_path), prefixes in external_prefix_batches.items():
        lines = metadata_tool.read_lines(target_path)
        for prefix in prefixes:
            lines = metadata_tool.remove_prefix(lines, kind, prefix)
        metadata_tool.write_lines(target_path, lines, kind, preserve_from=target_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    vendor_parser = subparsers.add_parser(
        "merge-vendor",
        help="按版本与 CIL ABI 约束合并原包 vendor SELinux 文件",
    )
    vendor_parser.add_argument("--target-dir", required=True, type=Path)
    vendor_parser.add_argument("--source-dir", required=True, type=Path)
    vendor_parser.add_argument("--output-dir", required=True, type=Path)
    vendor_parser.add_argument("--contexts-only", action="store_true", help="Use existing target-type contexts fallback across explicit ABI mismatch")

    policy_parser = subparsers.add_parser(
        "merge-policy",
        help="把一个或多个补丁片段合并到最终 vendor CIL",
    )
    policy_parser.add_argument("--policy", required=True, type=Path)
    policy_parser.add_argument("--output", required=True, type=Path)
    policy_parser.add_argument("--api-version", required=True)
    policy_parser.add_argument(
        "--fragment",
        action="append",
        type=Path,
        default=[],
        help="CIL 片段文件，可重复指定；片段内容由调用方补丁提供",
    )
    policy_parser.add_argument(
        "--replace-marker",
        action="append",
        default=[],
        help="替换旧托管块的 provider 名称（需同时存在对应 END marker）",
    )
    contexts_parser = subparsers.add_parser(
        "normalize-contexts",
        help="把已导入的托管 contexts 块确定性归位到文件末尾",
    )
    contexts_parser.add_argument("--contexts", required=True, type=Path)
    contexts_parser.add_argument("--output", required=True, type=Path)
    contexts_parser.add_argument("--filename", required=True, choices=CONTEXT_FILES)

    batch_parser = subparsers.add_parser(
        "batch-context-bundles",
        help="批量校验、合并、规范化并验证一组 SELinux context 片段",
    )
    batch_parser.add_argument(
        "--mode",
        required=True,
        choices=("check-ownership", "apply", "verify-only"),
    )
    batch_parser.add_argument("--manifest", required=True, type=Path)
    batch_parser.add_argument(
        "--target",
        nargs=2,
        action="append",
        default=[],
        metavar=("TARGET_NAME", "PATH"),
    )
    batch_parser.add_argument(
        "--core-policy",
        action="append",
        type=Path,
        default=[],
    )
    batch_parser.add_argument(
        "--extra-property-policy",
        action="append",
        type=Path,
        default=[],
    )
    batch_parser.add_argument("--metadata-tool", type=Path)
    batch_parser.add_argument(
        "--normalize",
        nargs=2,
        action="append",
        default=[],
        metavar=("TARGET_NAME", "LOGICAL_FILENAME"),
    )
    batch_parser.add_argument(
        "--remove-metadata-prefix",
        nargs=3,
        action="append",
        default=[],
        metavar=("KIND", "PATH", "PREFIX"),
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "merge-vendor":
            merge_directories(args.target_dir, args.source_dir, args.output_dir, args.contexts_only)
        elif args.command == "merge-policy":
            ensure_regular_file(args.policy, "目标 vendor policy")
            fragments: list[str] = []
            for fragment_path in args.fragment:
                ensure_regular_file(fragment_path, "SELinux 片段")
                fragments.append(fragment_path.read_text(encoding="utf-8"))
            replace_markers: list[tuple[str, str]] = []
            for marker_name in args.replace_marker:
                if marker_name == "common/fix_vendor_avc":
                    replace_markers.append(
                        (LEGACY_AVC_BEGIN_MARKER, LEGACY_AVC_END_MARKER)
                    )
                elif marker_name == "common/merge_vendor_sepolicy":
                    replace_markers.append(
                        (LEGACY_CIL_BEGIN_MARKER, LEGACY_CIL_END_MARKER)
                    )
                else:
                    raise MergeError(f"不支持替换的 SELinux marker：{marker_name}")
            merged, added, conflicts, attributes = merge_policy_fragments(
                args.policy.read_text(encoding="utf-8"),
                fragments,
                args.api_version,
                tuple(replace_markers),
            )
            write_output_file(args.output, merged, "SELinux policy 输出")
            print(
                f"vendor policy: 新增 {added} 条，底包优先跳过 {conflicts} 条 genfscon 冲突，"
                f"合并 {attributes} 个 typeattributeset"
            )
        elif args.command == "normalize-contexts":
            ensure_regular_file(args.contexts, "SELinux contexts")
            normalized = normalize_managed_contexts(
                args.contexts.read_text(encoding="utf-8"),
                args.filename,
            )
            write_output_file(args.output, normalized, "SELinux contexts 规范化输出")
        elif args.command == "batch-context-bundles":
            batch_context_bundles(
                mode=args.mode,
                manifest_path=args.manifest,
                target_map={name: Path(path) for name, path in args.target},
                core_policies=list(args.core_policy),
                extra_property_policies=list(args.extra_property_policy),
                metadata_tool_path=args.metadata_tool,
                normalizations=[(name, filename) for name, filename in args.normalize],
                remove_prefixes=[
                    (kind, Path(path), prefix)
                    for kind, path, prefix in args.remove_metadata_prefix
                ],
            )
        else:  # pragma: no cover - argparse enforces the choices
            raise MergeError(f"未知 SELinux 合并命令：{args.command}")
    except (OSError, UnicodeError, MergeError, RuntimeError) as error:
        print(f"! vendor SELinux 合并：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
